---
title: Rem, tickets and self-work from the CLI
description: Script Rem's chat, tasks, memories, alerts and settings, the global Kanban board and self-work with the Raticode CLI.
pageClass: docs-layout
---

# Rem, tickets and self-work from the CLI

::: info New in 0.5.3
These commands arrived in Raticode 0.5.3. Earlier versions don't have them.
:::

`Raticode rem`, `Raticode tickets` and `Raticode selfwork` let a script or a remote box use Rem, the [global board](../rem/board.md) and self-work without the desktop window. They're built for scripts, with no prompts, menus or screens.

- Every command sends a request to a running Raticode backend, through the same API the desktop window and the phone use.
- The CLI never opens Rem's database, so the app's rules apply exactly as in the window.
- The CLI finds a [headless backend](./headless.md) on its own. It can't find the desktop app's backend yet, because the app doesn't publish its address or token. With only the desktop app running, these commands can't reach it.
- The [CLI reference](./cli.md) explains how the CLI finds the backend and its token. The token is never accepted on the command line.

## Output and exit codes

These commands follow the [backend client's script contract](./cli.md#output-and-exit-codes):

- One JSON object on stdout: `{"ok", "command", "data", "error", "warnings"}`, plus `request_id` when the command sent one.
- Messages for people on stderr.
- Exit codes 0 to 8.
- `--output text` prints a short summary instead, and `--output ndjson` prints one object per line.
- Each command takes `--endpoint`, `--token-file` and `--data-dir` to find the backend.

The exit codes that matter most here:

| Exit | Meaning |
| --- | --- |
| 0 | Done |
| 1 | Failed, or a task run ended without succeeding |
| 2 | Invalid input, or the app refused the change, such as moving a proposal you haven't approved |
| 3 | Not found |
| 4 | The record changed since `--expected-revision` |
| 5 | Not allowed: a wrong token, or a decision only you can make (error code `user_only`) |
| 6 | The backend isn't reachable |
| 7 | A task run is waiting on you |
| 8 | Timed out, or the outcome is unknown |

Safe retries and stale edits:

- `--request-id` makes a message, task, ticket or comment safe to retry. Sending the same ID again doesn't add it twice. Without it, each command makes one and reports it in `request_id`.
- Changes to tickets, tasks and self-work settings take `--expected-revision`, the `revision` from the matching `show`, `list` or `status` command. If someone changed the record since, the command exits 4 and changes nothing.

Streams:

- `rem follow` and `rem notices --watch` print `{"kind": "event", "data": ...}` for each message or alert, and end with the result object marked `"kind": "result"`.
- With `--timeout` they exit 8 when time runs out, like `Raticode api --follow`. Ctrl+C ends them with exit 0.

## Rem's chat

```bash
Raticode rem say "Summarize last night's failures" --wait --timeout 5m
Raticode rem messages --tail 20
Raticode rem messages --after 1532
Raticode rem search "release notes"
Raticode rem follow --timeout 30m
Raticode rem cancel-reply --message rem-msg-123
Raticode rem read-now
Raticode rem take-back rem-msg-124
Raticode rem send-to rem-msg-118 Pax
Raticode rem conversation-thread rem-msg-120 --pin --name "Login bug"
```

- `say` sends a message as if typed in the app.
  - `--wait` waits for Rem's reply and prints it. Without it, the command returns once Rem has the message.
  - `-` reads the message from stdin, and `--refers-to ID` replies to an earlier message.
  - `--replaces ID` sends an edit of a message Rem hasn't read yet, or of your last message after `cancel-reply` stopped Rem's reply to it. The edit takes that message's place: among your unread messages, where it restarts Rem's 10-second wait, or after the cancelled reply, which Rem answers. Editing a message Rem has read and answered is refused; for any other message it's sent as a new one. See [How Rem reads your messages](../rem/home.md#how-rem-reads-your-messages) and [Cancel a reply](../rem/home.md#cancel-a-reply). *New in 0.7.0.*
- `messages` reads the chat. Each message has a position, `seq`. Pass the answer's `last` as `--after` next time to read only what's new.
- `search` finds words in the whole saved chat, like the app's search. No model reads the query.
- `follow` prints each new message as it arrives until it is stopped or `--timeout` passes.
- `cancel-reply` stops the reply Rem is still reading or thinking about, like **Cancel** in the chat. With `--message ID` (the `request_id` `say` printed) it stops only the reply to that message, including one of several replies Rem writes at once (*Changed in Raticode 0.7.2*). Its result says `"cancelled": true` when it stopped one; once Rem acts on its answer, such as starting a task, nothing is cancelled. See [Cancel a reply](../rem/home.md#cancel-a-reply). *New in 0.7.0.*
- `read-now` has Rem read your unread messages now, like **Read now** in the chat, instead of after its 10-second wait. They are still read together. Its result lists the messages read in `read`; while Rem is replying, it reads them too and Rem answers them in a reply of their own beside that one (*Changed in Raticode 0.7.2*; 0.7.1 read nothing then). See [How Rem reads your messages](../rem/home.md#how-rem-reads-your-messages). *New in 0.7.0.*
- `conversation-thread ID` pins (`--pin`/`--unpin`), renames (`--name`; an empty name goes back to the first message's words, or for a self-work thread to its objective's name) or marks read (`--read`/`--unread`) one conversation thread, like the **Conversations** pane. `ID` is the thread's first message; `messages` shows each message's `reply_root`. See [Conversation threads](../rem/home.md#conversation-threads). *New in 0.7.0.*
- `take-back ID` takes back a message Rem hasn't read yet, like **Take back** in the chat: Rem never reads it, and the command prints its text (the result's `taken_back` holds the whole message) so nothing is lost. Once Rem has read the message it is refused with *Rem has already read this message. Cancel the reply to change it.* *New in 0.7.0.*
- `send-to ID REM` sends your message to another Rem, like **Send to…** under its **Auto-routed to** line: that Rem answers it instead, and the line says you sent it. `REM` is a Rem's name or id, `rem` for Rem. The first Rem's reply keeps going; `cancel-reply` stops it. It's refused for a message Rem hasn't read yet, for the Rem that already has it, and for a Rem that already answered it. Agent tokens can't use it. See [Send a message to another Rem](../rem/rems.md#send-a-message-to-another-rem). *New in Raticode 0.8.0.*

## Tasks and runs

```bash
Raticode rem tasks list --needs-you
Raticode rem tasks create --title "Nightly check" --type research --prompt "Check the build" \
  --schedule '{"kind": "daily", "local_time": "06:00", "timezone": "UTC"}'
Raticode rem tasks create --title "Fix the audit findings" --type develop --project . \
  --prompt "Fix what the audit found" --after AUDIT_TASK_ID
Raticode rem tasks create --title "Find the slowdown" --type research --project . \
  --prompt "Why did startup slow down?" --computer DESKTOP_ID
Raticode rem tasks show TASK_ID
Raticode rem tasks edit TASK_ID --expected-revision 3 --prompt "Check the build and tests"
Raticode rem tasks run TASK_ID --wait --timeout 1h
Raticode rem tasks wait TASK_ID --timeout 30m
Raticode rem tasks pause TASK_ID --cancel-current
Raticode rem tasks resume TASK_ID --expected-revision 4
Raticode rem tasks delete TASK_ID --yes
Raticode rem tasks archive
Raticode rem tasks unarchive TASK_ID
Raticode rem tasks list --archived
Raticode rem tasks make-workflow TASK_ID
Raticode rem tasks switch-over TASK_ID --yes
Raticode rem runs show RUN_ID
Raticode rem runs pause RUN_ID
Raticode rem runs resume RUN_ID
Raticode rem runs cancel RUN_ID
Raticode rem runs acknowledge-all
Raticode rem tasks wake TASK_ID
Raticode rem thread send THREAD_ID "Use the staging database"
```

- A task with no `--schedule` runs once, now.
- `tasks list` leaves each task's prompt out, so it stays quick with many tasks. `tasks show` prints one task with its prompt.
- `tasks list` also leaves out [archived tasks](../rem/home.md#archive-finished-tasks): finished more than 7 days ago, or archived by you. `tasks list --archived` lists only those, newest first. `tasks archive` is **Archive all**: it archives every task in **Done**, or just the `TASK_ID`s you name, and prints how many. `tasks unarchive TASK_ID` is **Move back to Done**. Nothing is deleted. *New in Raticode 0.8.0.*
- `--spec FILE` adds other task fields from a JSON file, such as `provider`, `model` or `acceptance_criteria`.
- `--provider`, `--model` and `--account` set the task thread's provider, model and account, like the thread picker's [Account menu](../rem/providers.md#choose-a-thread-s-account). The account wins over Rem's account setting; `Raticode provider account list` names the accounts with their sign-in state; with `--format json` each one also has `last_reading`, its newest weekly and 5-hour percentages.
- `--computer ID` pins the task to one computer from `Raticode computers list`. On a paired desktop it runs as that desktop's own Rem task, for research and conversation tasks only; this computer keeps a stand-in run with its answer and report path, and `runs cancel` stops it there ([Run a task on a paired desktop](../rem/home.md#run-a-task-on-a-paired-desktop), experimental).
- `runs pause` and `runs resume` [pause a run and resume it](../rem/home.md#pause-and-resume-a-task) in the same thread. `tasks pause` and `tasks resume` are for a repeating task's schedule.
- `runs acknowledge` and `runs retry-review` match the app's buttons. `runs acknowledge-all` is [Dismiss all](../rem/home.md#dismiss-all-updates): it dismisses every task update at once and leaves tasks that still need your answer, printing how many it dismissed and how many still need you. `thread show` reads a task's work thread.
- `tasks make-workflow` starts the [Make it a workflow](../rem/home.md#make-it-a-workflow) task for a repeating task that passed twice. `tasks switch-over` prints the drafted workflow's files and the cron trigger it would add; with `--yes` it adds the trigger, approves exactly that version and pauses the task's schedule (`--unseen` also approves files the diff couldn't show in full). It's refused inside an agent turn. `tasks resume` undoes it.
- A task whose worker is [sleeping](../rem/home.md#long-waits-and-time-limits) shows as `sleeping` in `tasks list --output text`, with what it waits for and its next check. Its run's `sleep` field has the details. `tasks wake TASK_ID` (or `runs wake RUN_ID`) wakes it now, like **Wake now** in the app.
- `runs show` names the provider app and version each worker and reviewer turn started, such as *Provider: Claude Code 2.3.1 (worker, reviewer)*. JSON output has them in the run's `turns`, each with `role` (`execute` for the worker, `verify` for the reviewer), `provider`, `provider_version` (`null` when it couldn't be read) and `started_at`. A failed or blocked run whose task last passed with another version of that app adds a line such as *Claude Code changed from 2.3.0 to 2.3.1 since the last passing run.*, and its JSON has `provider_version_changes`. Runs saved before this show neither. New in 0.6.0.
- A research or conversation task that waits for room while a paired desktop has room for it carries a `suggestion` on its run, and `runs show RUN_ID --output text` prints it, such as *Desktop B has room: Run there*. `runs run-there RUN_ID` is **Run there** in the app: it pins the run to that desktop, where it runs as that desktop's own Rem task, and counts as your own start. Nothing goes there until you run it. See [Run waiting work on a paired desktop](../rem/home.md#run-waiting-work-on-a-paired-desktop).

### What a thread sends

```bash
Raticode rem context THREAD_ID
Raticode rem context THREAD_ID --turns 10 --output text
```

`rem context` shows how big each part of a thread's prompt was, newest turn first: its characters, an estimated token count (characters divided by 4) and whether the turn sent it, a resumed session [kept it](../rem/usage.md#what-each-turn-sends), or the worker reads it from a file (`in a file`). It works for any thread, a Rem task's or your own. Only sizes are recorded, never the text. New in 0.6.0.

```bash
Raticode rem context
Raticode rem context --call chat_reply --output text
Raticode rem context --run RUN_ID
```

Without a thread ID, `rem context` lists [Rem's own model calls](../rem/usage.md#rem-s-own-calls), newest first, with the same sizes for each part. `--call` keeps one kind: `chat_reply`, `worker_answer`, `conversation`, `task_update`, `self_work_plan`, `self_work_fit`, `self_work_stop`, `route` (picking which of [several Rems](../rem/rems.md#who-answers-a-message) answers a message, new in 0.7.0) or `objective_ideas` (an [Ask Rem](../rem/board.md#ask-rem-for-a-project-s-objectives) press, from 0.6.2). Calls recorded before self-work's three checks were split keep the older `self_work` kind and still show in the list and counts; `--call self_work` lists only those. `--run` keeps the calls about one task run. JSON output has `calls`, each with its `call` kind, `parts`, `attempt` (`first`, `reformat`, `repair` or `read`) and `failed`, and `call_count`. `by_kind` counts every kept call that matches the filters, per kind: `calls`, `reasked` (reformats and repairs: asked again because the answer couldn't be used), `failed`, and `attempts` with a count for each attempt. Each kind's `versions` splits those calls by the [version of the fixed rules](../rem/usage.md#rem-s-own-calls) they were sent with, newest rules first: `version` (`null` for calls with no fixed rules or recorded before versions were kept), `calls`, `re_asked`, `failed`, `first_seen`, `last_seen`, and `current` on the version of the kind's newest call. Each call in `calls` has its `rules_version` and `faults`: the fields of its answer that didn't validate, each with `loc` (such as `summary`, `suggestions.2` or `(answer)` for the answer as a whole), `type` (the validation error, such as `missing`) and `fixed` when Raticode fixed it without asking again. Each kind's `faults` counts them: `loc`, `type`, `calls` with that fault and how many of those were `fixed`. Text output ends with the same counts, one line per rules version and one per invalid field under each kind. `faults` is new in 0.7.0. See [what re-asked and failed mean](../rem/usage.md#rem-s-own-calls).

### Waiting on other tasks

- `--after TASK_OR_RUN_ID`, repeated for several, makes a one-time task [wait for other tasks](../rem/home.md#start-a-task-after-another) and start once they all succeed.
- `tasks edit --after` changes what a waiting task waits for. `--clear-after` starts it as scheduled.
- A waiting task's `dependency` says whether it's `waiting` or `held`, and why. `tasks list --output text` shows it.
- `tasks run` on a waiting task starts it now.
- Other [start conditions](../rem/home.md#start-at-a-time-or-after-what-is-running) are set by asking Rem. Each one is an entry in `dependency.prerequisites` with a `kind`: `task`, `run`, `time`, `idle` or `self_work`.

### Exit codes for `run --wait` and `wait`

| Exit | When |
| --- | --- |
| 0 | The run succeeded |
| 7 | The run needs you |
| 1 | The run failed or was stopped |
| 8 | Time ran out. The run keeps going |

## Memories

```bash
Raticode rem memories list
Raticode rem memories add "Deploys happen on Tuesdays"
Raticode rem memories edit MEMORY_ID "Deploys happen on Wednesdays"
Raticode rem memories add "Release notes go in CHANGELOG.md" --project /path/to/project
Raticode rem memories edit MEMORY_ID --project /path/to/project
Raticode rem memories edit MEMORY_ID --global
Raticode rem memories add "In Oslo for the summit" --until 2026-06-30
Raticode rem memories edit MEMORY_ID --until 2026-07-01
Raticode rem memories edit MEMORY_ID --keep
Raticode rem memories forget MEMORY_ID
Raticode rem memories mode paused
Raticode rem memories undo MESSAGE_ID
```

These work as in [What Rem remembers](../rem/home.md#what-rem-remembers). Text that looks like a password or key is refused. `--project` takes the root folder of an open project and makes the memory apply only to work there; `--global` makes it apply everywhere again. See [Project memories](../rem/home.md#project-memories). `--until` sets the last day a memory applies (a date, or a date and time with its timezone); after it, Rem stops using the memory but keeps it listed. `--keep` removes the end date. See [Memories with an end date](../rem/home.md#memories-with-an-end-date).

## Decisions

```bash
Raticode rem decisions list
Raticode rem decisions list --project /path/to/project
Raticode rem decisions show D-3
Raticode rem decisions use D-3
Raticode rem decisions change D-3 "pytest -q"
Raticode rem decisions edit D-3 --why "Faster than the full suite"
Raticode rem decisions reject D-4
Raticode rem decisions reopen D-3
Raticode rem decisions forget D-3
Raticode rem decisions retire D-7
Raticode rem decisions add branch.integration main --project /path/to/project
Raticode rem decisions add adr:workflow-format "Workflows are written in Rattish, never TOML" \
  --project /path/to/project --record --applies-to "src/rattish/**" --forbids "**/*.toml"
Raticode rem decisions edit D-7 --consequences "Old TOML files need converting" --note "clarified"
Raticode rem decisions replace D-7 "Workflows are Rattish; TOML only for imports" --note "import support"
Raticode rem decisions confirm-edit E-2
Raticode rem decisions cancel-edit E-2
Raticode rem decisions scan /path/to/project
Raticode rem decisions scan /path/to/project --preview
Raticode rem decisions paths --id D-7 --applies-to "src/workflows/**" --forbids "**/*.toml"
Raticode rem decisions paths --project /path/to/project --applies-to "docs/adr/**"
```

These work as in [Rem's decisions](../rem/home.md#rem-s-decisions). `use` takes Rem's recommended answer and `change` gives your own; work that stopped for the question continues with your answer. `reject` turns a question down, `reopen` asks a decided question again as a new card while the decision stays in force until you answer it, and `forget` deletes the entry. A [decision record](../rem/home.md#retire-a-record) whose file is already in the repository can't be deleted: `forget` is refused for it, and `retire` keeps it turned down, stops workers getting it, and rewrites its file with `status: rejected`, committed on the landing branch. `retire` is refused for a decision with no file; `forget` that one. `add` records a decision yourself under a topic key; with `--record` (and `--project`) it is a [decision record](../rem/home.md#decision-records) written into the project's repository, with `--context`, `--options`, `--consequences`, `--check`, and repeatable `--applies-to`, `--forbids` and `--signal`. `edit` takes the same record parts and `--note`; `replace` writes a new decision that replaces one in force, keeping a record's parts unless you give new ones. `scan` reads the project's files and git history for its check command, landing branch and decision folder (see [How Rem finds the answers](../rem/home.md#how-rem-finds-the-answers)) and files what it finds; `--preview` only shows it. `confirm-edit` and `cancel-edit` press **OK** or **Cancel** on a change you [asked Rem for in chat](../rem/home.md#ask-rem-to-change-a-decision); `list` shows the changes still waiting, each with its ID (`E-2`) and the before and after of each part. Under each waiting question `list` prints who asked it, when, and what waits on it, such as `Asked by REM-249 · 21 Nov · REM-249 waits for this` (in JSON, the item's `asked` block). New in 0.6.0. `confirm-edit` is refused when the decision changed after Rem showed the change. `show` includes Raticode's last run of a decided check command, and for a record it prints next to each Applies to and Never path how many tracked files it matches on the landing branch, such as `docs/releasing.md (1 file)`, `github/workflows/** (matches no files)` or `secrets/** (matches 3 files that exist now)`. `paths` counts paths before you save them: `--id` counts in a decision's project (for `edit` or `replace`) and `--project` in a folder (for `add`). It changes nothing, and a count never stops a save, since a path can be planned. Path counts are new in 0.6.0. Each other change takes `--expected-revision` to refuse it when the list changed since you read it. Agent tokens can read decisions but can't change them.

## Landing

```bash
Raticode rem landing show
Raticode rem landing set --automatic off
Raticode rem landing set --branch main
Raticode rem landing set --project /path/to/project --automatic on
Raticode rem landing set --project /path/to/project --automatic default
Raticode rem landing set --project /path/to/project --branch release
```

These work as in [Turn landing off, or land somewhere else](../rem/home.md#turn-landing-off-or-land-somewhere-else). `show` prints whether Raticode lands finished work by itself and the default landing branch, then each open project's landing branch and whether its work lands, and where each comes from (`--project` shows one folder). `set` without `--project` changes the defaults for every project: `--automatic on|off` and `--branch` (the branch for projects with no landing branch decision, or `''` for none). With `--project`, `--automatic default` makes the project follow the default again, and `--branch` becomes the project's landing branch decision, recorded as yours. That branch must exist in the project's repository: a name it doesn't have is refused with some of the branches it does have. `--project` is a folder path resolved where you type the command, so `--project .` means the folder you're in. A folder that doesn't exist is refused, except with `--automatic default`, which still clears a setting kept for a project folder you have since moved or deleted. Agent tokens can read these settings but can't change them. *New in 0.7.0.*

## Screenshot review

```bash
Raticode rem screenshot-review show
Raticode rem screenshot-review set on
Raticode rem screenshot-review set off
```

These work as in [UI changes are checked from screenshots](../rem/home.md#ui-changes-are-checked-from-screenshots). `show` prints whether reviews of develop and maintain work that changes UI take and look at screenshots. `set on` turns that on from the next worker turn and review, and `set off` turns it off. It's off until you turn it on. Agent tokens can read the setting but can't change it. *New in Raticode 0.7.2.*

## Alerts

```bash
Raticode rem notices
Raticode rem notices --cursor c1.1532.40.12.7
Raticode rem notices --watch --include needs_you
```

`notices` returns what needs you or finished since a cursor: Rem tasks that need your answer or finished, self-work proposals waiting for approval, and workflow messages, the notices a [notification](../nodes/notification.md) node with `channel: phone` stored for your phone.

- The first read returns no alerts, only the cursor to start from, so a new script doesn't get the whole history. Save the answer's `cursor` and pass it next time.
- `--include` picks from `needs_you`, `finished`, `proposals` and `workflow`. A `workflow` alert names its `workflow_id` and `run_id`; read that run with `Raticode rattish logs WORKFLOW_ID RUN_ID`. Its `source` says what left it: `notification` for a notification node, `trigger_approval` or `daily-limit` for a trigger that stopped starting (no `run_id`), or `usage-limit` for a provider usage limit. *`source` is new in Raticode 0.8.0.* After a run's first 20 notices, its one "And N more from this run" alert has `more_from_run` set to N. `dropped` counts workflow notices deleted before this read reached them (the computer keeps the newest 500); `--watch` prints them as one alert with `"kind": "dropped"`. A question of Rem's that waits for you while no task stops for it ([auto mode](../rem/home.md#auto-mode-decides-for-you)) is one `needs_you` alert with `"kind": "decision"`, its `project_name` and a `decision` object with `id`, `question` and `recommended`.
- For what's waiting right now, use `rem tasks list --needs-you` or `tickets list --proposals`.

## Rem's settings

```bash
Raticode rem settings show
Raticode rem settings export --file rem.json
Raticode rem settings apply --file rem.json
```

- The file holds Rem's providers, models, efforts, accounts, projects, resources, browser and board setting, in the form `export` writes. `apply` replaces all of them.
- `self_work_accounts` is [which account self-work uses](../rem/board.md#which-account-self-work-uses) with each provider, such as `{"claude_code": "spare"}`. A provider it leaves out follows Rem's setting. The desktop window doesn't send it, so its once-a-minute resend leaves what you applied in place.
- While the desktop window is open, it sends its own Rem settings every minute and replaces what you applied. Change them in **Settings > Rem** there instead.
- The skill and MCP library has its own commands. See [Tools, skills and MCP](../rem/resources.md#add-skills-and-mcp-servers-from-the-cli).

## Rems

*New in 0.7.0.* [Several Rems](../rem/rems.md): list, add, change and remove them.

```bash
Raticode rem rems list
Raticode rem rems add Hamtaro --picture amber --for "Security reviews with Codex" \
  --project ~/Projects/auto-day-trading --max-threads 2
Raticode rem rems edit Hamtaro --self-work on --approve-own on --confirm-auto-approve \
  --config '{"provider": "codex", "provider_accounts": {"codex": "spare"}}'
Raticode rem rems edit rem --max-threads 3
Raticode rem rems edit Hamtaro --retry-blocked off
Raticode rem rems edit rem --fallbacks '[{"provider": "codex", "model": "gpt-5.5"}, {"provider": "cursor"}]'
Raticode rem rems edit rem --stop-fallback
Raticode rem rems remove Hamtaro
Raticode rem tasks edit TASK_ID --expected-revision 4 --rem Cody
Raticode rem commits landing --since 2026-12-01 --until 2026-12-07 --branch dev
Raticode rem commits list ~/Projects/auto-day-trading
```

- `add` takes a one-word name; the rest is optional. Without a name, such as `Raticode rem rems add --picture teal`, the Rem gets a random rat name that no Rem uses, as a blank name does in **Add a Rem**. A new Rem starts with self-work off and Rem's models and accounts.
- *Changed in Raticode 0.8.0.* If you omit `--picture` on `add`, or omit `picture` in an API request to add a Rem, Raticode uses the least used colour among the Rems you've added and still have. Ties go to the first colour in palette order (teal, amber, rose, violet, lime, sky, coral, slate). You can specify a colour another Rem uses.
- `edit` and `remove` take a Rem's name or id; `rem` is the default Rem. Only what you pass changes. `--project` replaces the Rem's whole project list; repeat it for several. The default Rem's name can't change, and it can't be removed.
- `remove` gives the Rem's tickets, tasks and objectives to Rem.
- `rem tasks edit --rem` gives a task to another Rem, by name or id, from its next run ([Which Rem owns a task](../rem/rems.md#which-rem-owns-a-task)).
- `rem commits landing` counts each Rem's commits, how many landed and its `landing_rate` (landed divided by commits, `null` with none) for local days `--since` to `--until`, both included; without them, the last 7 days. `--branch dev` counts only landings on dev, and `landed_on` splits the landed ones by branch. `--project` limits it to one open project. `rem commits list PROJECT` gives `commits`, each recorded commit's ID with its Rem's id, and `rems`, their names. See [Which Rem made a commit](../rem/rems.md#which-rem-made-a-commit). *New in Raticode 0.8.0.*
- `--config` is only for the Rems you add. It replaces that Rem's own models and accounts: `chat_provider`, `chat_model`, `chat_effort`, `provider`, `model`, `effort` and `provider_accounts`. A key it leaves out follows Rem's settings. `rem rems edit rem --config` is refused and changes nothing (exit 2): Rem's own models and accounts are set in **Settings > Rem** or with [`rem settings`](#rem-s-settings).
- `--self-work`, `--pull-backlog`, `--retry-blocked` and `--approve-own` take `on` or `off`. `--retry-blocked` is the Rem's [Retry blocked tasks](../rem/board.md#blocked-tasks-get-another-try) switch, on by default. `--approve-own on` lets the Rem approve the tickets its self-work research finds without asking you, so it also needs `--confirm-auto-approve`, as `selfwork set --auto-approve` does; without it nothing changes (exit 2).
- `--fallbacks` sets a Rem's [fallback providers](../rem/rems.md#fallback-providers), any Rem's, Rem included: a JSON list in order, each with `provider` and an optional `model`, at most 5; `[]` clears it. `--stop-fallback` is **Stop using fallback model**: the Rem's work goes back to its own provider now. *New in Raticode 0.8.0.*
- JSON output has `rems` (each with `id`, `name`, `picture`, `instructions`, `projects`, `max_threads`, `self_work`, `config`, `fallback_providers`, `fallback` (the fallback standing in now, with `label`, `from_provider` and `until`, or why its self-work stopped, or `null`) and `running`), `revision`, `projects` (each open project with the names of the Rems it's enabled for), `pictures`, `accounts`, `providers`, `former` (removed Rems' names, kept for their messages), `fallback_hours` (how long a fallback stands in, 4) and `fallback_max` (how many fallback providers a Rem may list, 5).

## Tickets

```bash
Raticode tickets list --status todo --status in_progress
Raticode tickets list --proposals
Raticode tickets show REM-12
Raticode tickets create --title "Fix flaky test" --project ~/code/app --status backlog --request-id t-123
Raticode tickets edit REM-12 --expected-revision 2 --priority high
Raticode tickets create --title "Starter workflows" --waits-for REM-3 --waits-for REM-4
Raticode tickets edit REM-12 --expected-revision 3 --waits-for REM-9
Raticode tickets edit REM-12 --expected-revision 4 --clear-waits
Raticode tickets move REM-12 todo --expected-revision 3
Raticode tickets comment REM-12 "Seen on CI twice"
Raticode tickets comments REM-12
Raticode tickets approve REM-14 --expected-revision 1
Raticode tickets decline REM-15 --expected-revision 1 --reason "Not now"
Raticode tickets projects ~/code/app ~/code/site --expected-revision 2
```

- Name a ticket by key, such as `REM-12`, or by ID.
- `list` also returns the board's participants and projects, with the revisions `projects` needs. Each participant is a Rem, named by its id (`rem` for the default Rem).
- `projects` replaces the open projects a Rem may take tickets from in self-work. `--participant` names the Rem by its id from `list`; without it, the default Rem.
- `show` prints the ticket's [usage](../rem/board.md#usage-on-each-ticket): its runs' tokens, and how many calls a provider didn't report. Each ticket in `list` has the same `usage` object.
- Moving a ticket to `in_progress` starts Rem on it now, as on the board. A ticket that contradicts one of the project's decisions is blocked instead, and the command fails with the reason.
- A ticket that [violates decisions](../rem/board.md#self-work-keeps-to-decisions) is marked `(violates D-4)` in `list`, and `show` prints the reason. In JSON each ticket has `violates_decisions` (the decision IDs, empty when none) and `violation_reason`. New in 0.6.0.
- `--waits-for` lists the tickets that must be Done first, by key or ID; repeat it for several. On `edit` it replaces the whole list, and `--clear-waits` empties it. A loop or a ticket from another board is refused. `list` marks a waiting ticket with `(waits for REM-3)`, and `show` prints the list and any notice about a cancelled one. See [Tickets that wait for other tickets](../rem/board.md#tickets-that-wait-for-other-tickets).

## Self-work

```bash
Raticode selfwork status
Raticode selfwork report --mark-seen
Raticode selfwork start
Raticode selfwork on
Raticode selfwork off
Raticode selfwork window --until 19:00
Raticode selfwork window --from 23:00 --until 07:00 --timezone Asia/Irkutsk
Raticode selfwork window --until-running-done --then off
Raticode selfwork window --cancel WINDOW_ID
Raticode selfwork stop-when "REM-205 to REM-212 are done" --no-later-than 00:00
Raticode selfwork stop-when --no-later-than 23:00 --day today
Raticode selfwork stop-when --clear both
Raticode selfwork report --period
Raticode selfwork set --expected-revision 3 --enabled --max-threads 2 --no-auto-pull-backlog
Raticode selfwork set --expected-revision 4 --session-token-limit 500000 --rate-limit-percent 80
Raticode selfwork set --expected-revision 5 --daily-allowance-percent 11
Raticode selfwork set --expected-revision 5 --auto-approve --confirm-auto-approve
Raticode selfwork set --expected-revision 6 --no-auto-approve
Raticode selfwork set --expected-revision 7 --no-retry-blocked
Raticode selfwork set --expected-revision 8 --account claude_code=spare --account codex=auto
Raticode selfwork export > self-work.json
Raticode selfwork apply --file self-work.json
Raticode selfwork objectives
Raticode selfwork objectives add --text "Raise UX quality of the workflow studio"
Raticode selfwork objectives add --text "Make every starter run on Windows" --done-when "All starters pass on the Windows CI job"
Raticode selfwork objectives check --id OBJECTIVE_ID
Raticode selfwork objectives --limit 30 --offset 30
Raticode selfwork objectives add --project agent-trading --text "Cut the trading strategy's drawdowns"
Raticode selfwork objectives --project agent-trading
Raticode selfwork objectives edit --id OBJECTIVE_ID --project agent-trading
Raticode selfwork objectives edit --id OBJECTIVE_ID --global --done-when "No flaky runs for a week"
Raticode selfwork set --expected-revision 8 --effort Raticode=70 --effort agent-trading=30
```

- Apart from `objectives --rem`, these commands work on the default Rem's self-work. For a [Rem you added](../rem/rems.md), `rem rems edit` turns its self-work, backlog pulling, retrying blocked tasks and own approvals on or off and sets its max threads; its other self-work settings are in [its settings pane](../rem/rems.md#each-rem-s-settings).
- `status` shows whether self-work is on, what it's doing, how many of its tasks are paused, and its settings.
- `start` [starts self-work now](../rem/board.md#start-self-work-now), like telling Rem "start self-work now": it turns self-work on if it's off and doesn't wait for 15 quiet minutes. New in 0.6.1.
- `on` and `off` flip only the switch, like telling Rem "turn on self-work"; turned on, self-work waits for 15 quiet minutes. `set` changes several settings at once and needs `--expected-revision`.
- `--session-token-limit`, `--daily-token-limit` and `--rate-limit-percent` set the [self-work limits](../rem/board.md#self-work-limits); 0 turns one off. `status` shows them, and why self-work stopped starting new work when a limit is reached.
- `--daily-allowance-percent` sets the [daily cap on the weekly allowance](../rem/board.md#daily-cap-on-the-weekly-allowance) (new in 0.6.0); a percent above 0 chooses Daily cap and 0 turns it off. It's refused while Pace to reset is chosen.
- `--allowance-mode off|daily|pace` chooses how self-work uses a weekly allowance, and `--pace-aim N` (1 to 100, such as 50 for half the week) and `--pace-lead H` (0 to 24) set [Pace to reset](../rem/board.md#pace-to-reset)'s aim and finish (new in 0.6.0). `status` adds the pace line, such as "Pacing Codex's weekly allowance: 40% used, line 48.5%. Up to 2 tasks can start." `status` adds a line with today's use, naming the [account](../rem/providers.md#self-work-on-accounts) self-work runs on when it uses one.
- `--auto-approve` turns on [auto-approval](../rem/board.md#let-rem-approve-its-own-tickets): self-work's new ideas go to Backlog approved until self-work ends. It also needs `--confirm-auto-approve`; without it the command explains what the setting allows and changes nothing. `apply` needs the same flag when its file turns auto-approval on. `--no-auto-approve` turns it off. `status` shows how many tickets self-work approved this session.
- `--account PROVIDER=ACCOUNT` sets [which account self-work uses](../rem/board.md#which-account-self-work-uses) with that provider (new in 0.6.0): an account name, `auto` to choose by usage, `@default` for the default sign-in, or nothing after `=` for Rem's setting. Repeat it for several providers. `status` lists the choices, `export` writes them as `provider_accounts` and `apply` replaces them all.
- `objectives` lists the [self-work objectives](../rem/board.md#objectives) with their IDs (new in 0.6.0). `add`, `edit`, `remove`, `check` and `uncheck` change them as you, like the side pane; `--done-when` sets the doneness criteria, and `--expected-revision` refuses the change if the list moved on (exit 4). The list comes newest first with open ones above done ones, then the [stale](../rem/board.md#order-sessions-and-stale-objectives) ones done in earlier sessions under their own heading; the count is done/total for the current session. It shows 30 at a time: `--limit` (up to 500) and `--offset` page through the rest. `move` and `--index` are gone, since the order is fixed. From 0.6.1.
- `objectives --project NAME` lists one of Rem's projects' [own objectives](../rem/board.md#each-project-s-objectives-and-level-of-effort), which steer only that project's tickets and research, and `add --project NAME` adds one there; NAME is the project's name or folder. Without `--project`, `objectives` lists the global ones and then each project's own. `edit --id ID --project NAME` moves an objective to that project and `edit --id ID --global` moves it back to the global ones, with `--text` and `--done-when` changing it at the same time; it keeps its ID. A move into a list that is full or already has the same open objective is refused and leaves it where it was. New in 0.6.2.
- `objectives --rem NAME` lists or changes another [Rem's own objectives](../rem/rems.md#add-a-rem) instead of Rem's; NAME is the Rem's name or id, and `--project` then names one of that Rem's projects. Every action, including `ask`, takes it. *New in 0.7.0.*
- `objectives ask --project NAME` is the [Ask Rem](../rem/board.md#ask-rem-for-a-project-s-objectives) button: Rem reads that project and writes three to five broad, open-ended objectives for it, each a goal self-work can follow for a whole session. It returns at once while Rem writes in the background; `objectives --project NAME` lists them a minute or so later, and its `asking` field says how the ask went. A second ask while one is under way is refused (exit 4), and so is one for a full list (exit 2). New in 0.6.2.
- `--effort PROJECT=PERCENT` sets a project's [level of effort](../rem/board.md#level-of-effort): its share of self-work's threads. Repeat it for several projects; the ones you leave out share the rest so Rem's projects total 100%. `status` lists each project's level of effort and its threads now against its share. New in 0.6.2.
- `report` is the running report described in [Self-work](../rem/board.md#self-work). `report --period` prints the [report of the last self-work period](../rem/board.md#the-report-when-self-work-stops).
- `window` sets a [timed window](../rem/board.md#timed-self-work), like telling Rem. `--until HH:MM` and `--from HH:MM` are 24-hour times; `--until-day` and `--from-day` pick their day as `today`, `tonight`, `tomorrow` or `YYYY-MM-DD`, `--timezone` names a zone (the computer's by default) and `--then restore|on|off` sets the switch afterwards. `--stop --until HH:MM` ends the self-work running now at that time and leaves it off. `status` shows the windows with their IDs, and `--cancel` ends or drops one (exit 4 when it already ended or doesn't exist).
- `window` and `stop-when` check their times and days before sending them: a bad one is refused with exit 2, naming it, such as "--until takes HH:MM, such as 18:30, not '25:99'." A window that would end before it starts says so, such as "The window would end at 9:00 AM tomorrow, before it starts at 10:00 AM tomorrow (Asia/Irkutsk)." *Changed in Raticode 0.7.1. Before, a bad time or day got "That isn't a self-work window." and an end before the start got "has already passed".*
- `stop-when` sets [when the self-work running now stops](../rem/board.md#stop-condition-and-latest-time), like telling Rem: a condition in your words, which Rem checks after each self-work task finishes, and `--no-later-than HH:MM` (with `--day today|tonight|tomorrow|YYYY-MM-DD` and `--timezone`) as the latest time. An empty condition (`""`) clears it; `--clear condition|no-later-than|both` clears either or both, and `--revision` refuses the change if the stop moved on. Self-work must be on. `status` shows the condition, the latest time and Rem's last check. New in 0.6.0.
- `apply` takes the file `export` writes. It checks the current revision unless the file has `expected_revision`.
- Self-work spends provider allowance while nobody is watching, so turn it on deliberately on a remote box.

## Restore Rem's database

`Raticode rem restore-db` works on the files directly, without the backend, so quit Raticode first. It refuses while a running Raticode holds Rem, and inside a Rem or worker turn only `--list` works.

```bash
Raticode rem restore-db --list --format json
Raticode rem restore-db
Raticode rem restore-db --snapshot rem-home-20261114-030000Z.sqlite3
```

Without `--snapshot` it restores the newest copy that still passes SQLite's check. The current files are moved aside, never deleted, and Rem posts what was restored in its chat on the next start. Raticode does the same on its own when it finds the database damaged at startup. See [Rem's database backups](../knowledge/second-brain.md#rem-s-database-backups).

## What only you can do

The app keeps these decisions for you:

- approving or declining Rem's proposals
- marking a ticket done by hand
- choosing which projects each Rem may take tickets from
- changing Rem's and self-work's settings, including letting self-work approve its own tickets

The backend applies its usual rules to these commands. A proposal still has to be approved before it moves, and declined tickets stay declined.

Inside a Rem worker session (`RATICODE_AGENT_SESSION` is set) or another provider turn that Raticode started, the CLI refuses these commands with exit 5 and sends nothing. That keeps Rem from approving its own proposals or finishing its own tickets through the CLI.

::: warning A guard, not a boundary
The backend can't yet tell whether a request with your token came from you or an agent. Don't give agents a token that can act as you.
:::
