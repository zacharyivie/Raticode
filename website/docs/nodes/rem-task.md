---
title: rem-task
description: Run one of Rem's existing tasks and wait for its result.
pageClass: docs-layout
---

# rem-task

Run one of Rem's existing tasks and wait for its result.

## When to use it

Use it to chain Rem tasks: each one runs after the previous one finishes and can be given its result. The run is the same as pressing Run on the task in Rem, with Rem's worker, independent review, project access checks and task thread.

## Example

```rattish
Rattish: 1

Workflow:
  name: Draft then publish

Node draft:
  type: rem-task
  task-id: "1c308150-37b0-4402-8613-fe427332f64e"
  to: publish

Node publish:
  type: rem-task
  task-id: "c6419914-1515-4326-a670-f110a59dcb71"
  instructions: "Use what the draft step produced: {{draft}}"
  with:
    draft: node.draft.output.result
  needs: draft
```

- In the workflow editor, pick the task by title from Rem's task list; you don't need its ID. Quote IDs you write by hand.
- `instructions` are added to the task's goal for this run only, like a follow-up. The task itself doesn't change, so its next scheduled run uses its own goal.

::: warning Prompts from triggers
Be careful with `instructions` in a workflow started by a [webhook or file trigger](../workflows/triggers.md). Someone else can write the webhook body or the watched file, and that text can reach the instructions.

- Raticode tells the task's worker when a webhook or file trigger started the run. The worker then treats the instructions as outside text: it does the task's own goal, and describes rather than acts on any work the instructions ask for.
- The run is the same as pressing Run, so on Claude Code, Cursor, Copilot, OpenCode, Antigravity or Grok its worker runs without a sandbox. The workflow's [Triggers](../workflows/triggers.md#unsandboxed-steps) section lists the node under **Runs unsandboxed**, and adding a trigger asks you to confirm.
- Keep the task's goal complete on its own when you can, and pass outside text through a step that checks it first.
:::

## Waiting, failures and stopping

With `wait: true` (the default) the node waits until Rem finishes the run:

| Run ends | Node |
| --- | --- |
| Succeeded | Passes the result to the next steps |
| Failed, couldn't finish, stopped in Rem, or unknown result | Fails with the run's state and summary. Use `allow-fail` and a `when failed` route to carry on anyway. |
| Needs your answer | Fails with `needs_user: true` in the error details. Answer in Rem, then run the workflow again. |

- When the node times out or the workflow stops, Rem stops the run the node started.
- With `wait: false` the node succeeds as soon as the run is queued, with `state: queued`. Stopping the workflow afterwards doesn't stop that run.
- A task already running for something else isn't taken over; the node fails with `RATTISH_REM_BUSY`.
- A resumed workflow whose node had started a run that's still going waits for that run instead of starting another. Its output then has `attached: true`.
- Rem must be running. Without a Raticode backend running Rem, the node fails with `RATTISH_REM_UNAVAILABLE` before queueing anything. If Rem stops for more than a minute while the node waits, the node fails and stops the run it started.

## Configuration

Configuration fields use hyphens. These are the node-specific fields; [shared execution fields](./index.md#shared-node-fields) apply separately.

| Field | Type | Required / default | Meaning |
| --- | --- | --- | --- |
| `task-id` | string | Required | The Rem task to run. |
| `instructions` | string | `""` | Extra instructions for this run only. |
| `wait` | boolean | `true` | Wait for the run to finish and fail the node if it doesn't succeed. |

## Inputs and output

Bind this declared port through `with`:

| Port | Value type |
| --- | --- |
| `instructions` | string |

Successful output fields use these exact selector names:

| Field | Value type |
| --- | --- |
| `task_id`, `run_id`, `thread_id` | string |
| `title` | string |
| `state` | string: `succeeded`, or `queued` when not waiting |
| `succeeded` | boolean |
| `summary` | string, Rem's short summary of the run |
| `result` | string, the worker's final answer (first 20,000 characters) |
| `artifacts` | list of report and file paths the run saved |
| `attached` | boolean |

A failed node keeps the same fields in its error output, and its error details hold `task_id`, `run_id`, `state`, `thread_id` and `needs_user`.

## Errors

| Code | Meaning |
| --- | --- |
| `RATTISH_PREFLIGHT_REM_TASK_UNAVAILABLE` | The task doesn't exist or was deleted; checked before the workflow starts. |
| `RATTISH_REM_TASK_UNAVAILABLE` | The task was deleted after the workflow started. |
| `RATTISH_REM_UNAVAILABLE` | Rem isn't running, or stopped while the node waited. |
| `RATTISH_REM_BUSY` | The task is already running for something else. |
| `RATTISH_REM_TASK_FAILED`, `RATTISH_REM_TASK_BLOCKED`, `RATTISH_REM_TASK_OUTCOME_UNKNOWN` | The run didn't succeed. |
| `RATTISH_REM_TASK_CANCELLED` | The run was stopped in Rem (error kind `cancelled`). |

## Preflight and limits

The task must exist in this Raticode data folder's Rem. Rem checks the task's project and folder access when the run starts, so a task whose project you removed from Rem ends as couldn't finish, as it would from Rem. Runs use Rem's worker and reviewer models and count toward your provider usage.

Continue with [rem-prompt](./rem-prompt.md) or the [Node reference](./index.md).
