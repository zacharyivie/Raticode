---
title: Several Rems
description: Add Rems with their own name, picture, projects, models and self-work, talk to them with @, and let Rem route requests to the one that fits.
pageClass: docs-layout
---

# Several Rems

*New in 0.7.0.*

Rem can have company. Each Rem you add is one more coordinator in Rem's chat, like one more developer on your projects: it has its own name and picture, its own enabled projects, objectives and self-work, and can use other models and coding agent accounts than Rem. Memories, decisions, the board and your settings stay shared.

For example, one Rem on Codex can look for security problems in a project and file Backlog tickets, while another on Claude Code, with [auto-approval](./board.md#let-rem-approve-its-own-tickets) and backlog pulls on, picks those tickets up and fixes them.

## The default Rem

The Rem that was always there stays. It's named **Rem**, and the name can't change. It can't be removed either.

- It handles every project that no added Rem has.
- It reads every message that doesn't name another Rem and **routes** requests for work to the Rem that fits (see [Who answers a message](#who-answers-a-message)).
- It answers quick questions about any project, including other Rems' projects, unless you ask another Rem by name.

Its own settings, its projects and self-work, are in [its settings pane](#each-rem-s-settings) in the Rem plugin, like every Rem's. Its models and accounts are Rem's defaults in **Settings › Rem › Models and accounts**, which added Rems follow with **Same as Rem**.

## Add a Rem

**Settings › Rem › Rems** lists every Rem, one row each with its picture, name and a line such as *2 projects · Self-work on · Codex · 1 running*. Click a Rem's name to open [its settings](#each-rem-s-settings) beside Rem's chat in the Rem plugin. **Add a Rem**, under the list, asks for:

- **Picture** shows Rem's rat in eight colours. Click a picture, or press Tab to reach the selected picture and use the arrow keys to change it. *Changed in Raticode 0.8.0 and Raticode Mobile 0.42.0.* The selected picture has a checkmark and its colour appears by name beside **Picture**. On desktop and phone, **Add a Rem** suggests a colour used by the fewest Rems you've added. It picks at random among ties, so you see an unused colour while any are left. The default Rem and removed Rems don't count. You can reuse any colour. The form keeps your choice when the list refreshes. Raticode saves it when you add the Rem.
- **Name**: one word. It's how you address it, such as `@Pax`. The box shows a random rat name, such as *Remy*, that no Rem uses yet; leave it blank and the new Rem takes that name. Each time you add a Rem, it shows another unused one. Once every name on the list is used, it adds a number, such as *Remy2*.
- **What it's for**: optional. The Rem reads it with every message, and Rem uses it to pick who gets a request.
- **Enabled projects**: a checklist of the projects open in Raticode. A project can be enabled for several Rems; the list shows who else has it.
- **Max threads**: how many tasks it may run at once, 1 to 16. Each computer's [worker limit](../reference/settings.md) still caps all Rems together.
- **Work** and **Chat**: the provider, model and effort for the tasks it starts and for its replies, as described below.

A new Rem starts with self-work off and Rem's accounts. Adding it opens its settings in the Rem plugin, with the new Rem picked.

### Saved picture choices

*New in Raticode 0.8.0 and Raticode Mobile 0.42.0.* Choose **Edit picture** in **Add a Rem** or in [an added Rem's settings](#each-rem-s-settings). Pick a face, ears, fur and background. The large preview and **In chat** update together. **Cheerful** smiles with its mouth open, **Sleepy** has its eyes closed and **Curious** has wide eyes and one raised brow. **Round** ears stand up in a circle, **Pointed** ears rise to a tip and **Folded** ears flop over and hang beside the head. Outlines are a darker shade of the fur, never black. Pictures you've already saved keep their choices and show the same drawing on desktop and phone. Press Tab to move between groups and the arrow keys to try each choice. Screen readers announce the selected names.

On desktop, your draft and **In chat** stay in view as you scroll down to **Background**, even in a 640 × 480 window.

Opening the editor keeps your saved picture or the colour suggested in **Add a Rem**. Under **Starting pictures**, click **Sunny**, **Scout** or **Dusk** to try all four choices together. You can still change any part. For example, give Scout pointed ears and keep the curious face, amber fur and sky background.

In **Add a Rem**, click **Copy from a Rem** beside **Starting pictures** to see the names and custom pictures of Rems you've added. The option appears only if at least one of them has a custom picture. Choose a Rem to copy its face, ears, fur and background. You can change the ears or use **Shuffle** without changing the original Rem. All other settings stay as you entered them. **Cancel** keeps the picture you started with, including the suggested colour.

Once you save a different picture for an added Rem, **Edit picture** shows **Previous picture**. Click it to preview the last picture, even if it was just a colour. **Cancel** keeps the current picture. **Save** restores the preview on both devices. Each Rem keeps one previous picture, so you can switch back again. Saving the same picture leaves that choice in place.

If another Rem you've added has the same face, ears, fur and background, the preview shows a hint such as "Pax uses this picture too." For pictures saved with just a colour, the editor compares a cheerful face, round ears and that colour for both fur and background. The hint updates as you make changes or the Rems list refreshes. You can still save the picture or add the Rem.

**Shuffle** changes every unlocked part. Click the padlock beside **Face**, **Ears**, **Fur** or **Background** to keep that choice. Click the shuffle icon beside a single category to change only that choice. With all four locked, **Shuffle** is disabled.

Either way, the editor picks at random from pictures that no other Rem you've added uses. For example, start with **Scout** and leave only **Ears** unlocked. If another Rem uses the same picture with **Round** ears, you'll get **Pointed** ears. If both alternatives are in use, you'll get one at random with the match hint. You can still choose a match by hand and save it.

**Undo shuffle** brings back the draft you had just before the last shuffle. **Reset** brings back the picture you opened. Neither saves anything. Locks last until you close the editor. The picture you save opens with the same choices on your phone.

- For an existing Rem, **Save** applies the preview. **Cancel** or Escape closes the editor without saving.
- For a new Rem, **Use picture** returns to the form. You can reopen the editor and make more changes. The picture stays on the form until you add the Rem.

A refresh keeps your draft. If another device changes the picture, **Saved** appears beside **Your draft**. Both stay visible as you scroll, and **In chat** still shows your draft. **Keep saved** discards your draft. **Save mine** replaces the picture shown as **Saved**.

The eight pictures outside the editor change only the fur, as does the CLI's `--picture`. Pictures saved with just a colour keep their original look. Click a picture in chat to filter messages. On the phone, [Edit picture](../mobile/rem.md#edit-a-rem-s-picture) appears once the computer confirms it can save all four choices.

The board uses the same picture as chat. If you remove a Rem, its old messages keep a copy of all four choices. The default Rem keeps its own picture.

The phone checks the top-level `picture_parts_version` in the computer's `rem.rems` reply. The computer sends `1` even when you have only the default Rem. If the field is missing or the phone doesn't recognise the version, the phone offers only colours and sends just `picture` for a colour change. It never sends just the fur colour from a custom draft.

For API clients, the optional `picture_parts` field on add or edit takes all four choices together. For example, this saves a curious face with folded ears, amber fur and a sky background.

```json
{
  "picture_parts": {
    "version": 1,
    "face": "curious",
    "ears": "folded",
    "fur": "amber",
    "background": "sky"
  }
}
```

Version 1 accepts `cheerful`, `sleepy` or `curious` for the face and `round`, `pointed` or `folded` for the ears. Pick each colour separately from `teal`, `amber`, `rose`, `violet`, `lime`, `sky`, `coral` and `slate`. Older clients read the fur colour in `picture`.

## Each Rem's settings

Everything that belongs to one Rem, rather than to every Rem, is in that Rem's settings pane in the Rem plugin. Click the gear at the top right of Rem's chat, beside search and the **⋯** menu. The pane takes the threads' place in the side pane; the back arrow at its top brings the threads back, and so does leaving the Rem plugin. With the Rem plugin turned off in Settings › Plugins, a Rem's name in **Settings › Rem › Rems**, the board's **Self-work settings** and the other links still open the pane in the side pane, until its back arrow.

The Rems' pictures sit at the top of the pane, as they do in the chat and the side pane, and they are the same choice: pick Hamtaro here and the chat and the side pane show Hamtaro too. With no Rem picked, the pane asks you to pick one. With only Rem, it shows Rem's.

For every Rem, Rem included, the pane holds:

- **Self-work**: its switch, in the group's header, and **Max threads**, **Pull backlog tickets when threads are free**, **Retry blocked tasks** (on by default; see [Blocked tasks get another try](./board.md#blocked-tasks-get-another-try)), **Approve its own backlog tickets**, the **Accounts** its self-work runs on, its **Limits** (tokens per session and per day, rate limit use and **Allowance use**: Off, Daily cap or Pace to reset), its timed windows and **When to stop**, as described on the [board page](./board.md#self-work). Each computer's [worker limit](../reference/settings.md) still caps all Rems together. Turning on **Approve its own backlog tickets** asks first: **Turn on** confirms and **Keep asking me** leaves it off. The CLI needs `--confirm-auto-approve` for the same.
  Its limits and its [self-work report](./board.md#the-report-when-self-work-stops) count only its own self-work, on its own providers and accounts: a Rem set to Codex reports and caps its Codex use, never the Claude Code use of another Rem. *Changed in Raticode 0.7.0.*
- **Projects**: the projects it works in on its own. A project can be enabled for several Rems. Each project's objectives and level of effort are in the side pane.
- **Fallback providers**: the providers it moves to when its own provider breaks, in order. See [Fallback providers](#fallback-providers). *New in Raticode 0.8.0.*

An added Rem's pane also has, first:

- **Name**, **Picture** and **What it's for**. Click one of the eight pictures or use the arrow keys to save a fur colour immediately. Choose [Edit picture](#saved-picture-choices) to try changes before saving. *Changed in Raticode 0.8.0.* The colour name beside **Picture** and the checkmark show the current choice.
- **Models and accounts**: **Work** and **Chat**, the provider, model and effort for the tasks and self-work it starts and for its replies, in the same picker as a thread's. With **Same as Rem** ticked it follows Rem's settings, and the picker shows what that is; untick it to choose its own. A Rem whose chat has no provider of its own and Rem's chat has none either replies with its work selection. A model goes only with the provider it was chosen for: picking another provider starts on that provider's own default model, and a Rem set to Codex with no model of its own runs Codex's default model, never Rem's Claude model. Raticode clears a model saved for another maker's provider, such as a Claude model on Codex, when it starts. **Coding agent accounts** is per provider: **Same as Rem**, **Choose by usage** or a named account.
- **Remove**, at the end. It asks first and says what happens to what the Rem has, such as *Remove Hamtaro? Its 3 open tickets, 2 tasks and 5 objectives go to Rem. Its list of 2 projects and its self-work settings are deleted and won't come back if you add a Rem with this name again. Running work finishes, and old messages keep its name.* Anything it has none of is left out, and **Remove Hamtaro** confirms. Its tickets, its tasks (repeating ones included) and its objectives go to Rem in the same step, so nothing is left with a Rem that's gone: the tasks' next runs are Rem's, and its objectives join Rem's list, done ones included; one Rem already has, word for word, isn't listed twice. Its projects and self-work settings are deleted for good: adding a Rem with the same name starts it with none. Only its list of projects goes; the project folders and their files stay. Old messages keep its name and picture. *Changed in Raticode 0.8.0: until then its tasks kept the removed Rem and its objectives were deleted.*

*New in Raticode 0.8.0.* **Name** and **What it's for** update when another device saves a change. Leaving an untouched field saves nothing. If you were editing the same field, your draft stays in the box and the saved version appears below it. Choose **Keep saved** to discard your draft or **Save draft** to replace the version shown. If another change arrives first, compare the two versions again.

If the computer couldn't save your edit, **Name not saved** or **Instructions not saved** stays beside the field. Choose **Try again** to save it or **Discard draft** to go back to the saved text.

Settings that apply to every Rem stay in **Settings › Rem**: the Rems list and **Add a Rem**, Rem's default models and accounts, chat and threads, commits and landing, and the advanced settings. Settings › Rem no longer shows self-work's latest report; each report is still posted in Rem's chat when self-work stops.

Only you add, change or remove a Rem: in Settings and the Rem plugin, on the phone under **More › Desktop settings › Rems**, or with [`Raticode rem rems`](../reference/cli-rem.md#rems). Rem's chat can't change them, and Rems can't change any Rem's settings on their own.

## Fallback providers

*New in Raticode 0.8.0.*

Each Rem, Rem included, can list up to 5 **fallback providers** in its settings pane, in the order to try them: a provider and, if you like, a model (blank runs that provider's default model). The list is empty at first, and then nothing changes from before.

- **Ready or Unavailable**: a dot at the start of each fallback's provider menu says whether that provider works on this computer now: green when it's ready, amber when it isn't, an empty ring while it's being checked. Open the menu and each other provider says **Ready** or **Unavailable**, as in a thread's provider picker. A listed fallback whose provider isn't ready has a line under it, such as *Cursor isn't ready on this computer, so Rem will skip it.* To use it, set it up in **Settings > Providers**.
- **Add a fallback provider** adds the first ready coding provider other than the work provider that isn't already listed. It skips signed-out providers. If none qualifies, choose a provider and model, then select **Save fallback**. Add disappears when there are no choices left or you reach the limit.
- You can list different models from one provider once each. For the work provider (Codex if unset), choose a different named model. The menu leaves out the model used for work, including one inherited from the default Rem or set in **Settings > Providers**. For other providers, you can also use the default. If no models are listed, type the model name.
- **Model**: a menu of the models that provider reports, plus **Default model**. A provider that reports no models gets a box to type the model's name instead.

When one of the Rem's tasks fails because its provider can't serve it and trying again won't help, the Rem stops relying on that provider:

- **What counts**: the provider's sign-in ran out or was refused, it says it's down for maintenance, it stayed down or overloaded after Rem's [retries](./home.md#provider-problems-and-usage-limits), or its app isn't installed. A usage limit or a [model the app doesn't offer](./home.md#provider-problems-and-usage-limits) doesn't count: Rem waits for the reset or the model.
- **With fallback providers**: the Rem switches to the first one in the list that can work now (one whose sign-in hasn't run out and that hasn't failed in this outage; the broken provider itself, without another model, is skipped). The failed task goes back to the queue and runs again on the fallback, keeping its work so far, and every task and self-work pass of that Rem that would use the broken provider uses the fallback instead. If the fallback breaks too, the next one in the list takes over.
- **For 4 hours**: then the Rem's work goes back to its own provider, and Rem says so in the chat. A task waiting in the queue just runs on the Rem's provider from its next turn, so nothing is lost; a turn already running on the fallback finishes there. If the provider is still broken, the next failure switches again.
- **Stop using fallback model**: while a fallback stands in, a banner above Rem's chat says which one, why and how long is left, with a **Stop using fallback model** button. The same button is in the Rem's **Fallback providers** settings. It sends the Rem's work back to its own provider at once.
- **With none, or none left**: that Rem's self-work stops starting new work and says why in its status and its report, such as "Stopped starting new work: Claude Code failed because it is down for maintenance, and no fallback provider is set." A banner above the chat says it too, and when it starts again: "Tries again in 20 min, or as soon as Claude Code answers", counting down, or "Starts again once you sign in to Claude Code" when its sign-in ran out. The banner's **Try again now** button does what **Start now** does, and a Rem with no fallback providers also gets **Set fallback providers**, which opens that Rem's settings pane with its **Fallback providers** group open. Only that Rem stops; another Rem on another provider keeps working. It starts again by itself when the provider answers a call or, for a sign-in, when Rem's sign-in check finds it signed in; after an outage it tries one task again after 30 minutes, then after twice as long each time it fails again, up to 4 hours. Turning its self-work off and on, or **Start now**, tries again at once.
- **When everything is down**: each fallback is tried once per outage. While the stop holds, a task that retries on the Rem's own provider doesn't go through the fallbacks again: it uses up its usual retries and is then blocked, saying the provider was down or under maintenance. Rem posts one message for the switch and one for the stop, not one per retry.

Rem posts a message in the chat, as that Rem, each time it switches, goes back or stops. Set the list with `Raticode rem rems edit <Rem> --fallbacks` and end a switch with `--stop-fallback` ([Rems from the CLI](../reference/cli-rem.md#rems)). The phone shows the same banners above Rem's chat, with **Stop using fallback model** and **Try again now**, and sets the list in **Desktop settings › Rems**; see [Fallback providers on the phone](../mobile/rem.md#fallback-providers). *New in Raticode 0.8.0 and Raticode Mobile 0.42.0.*

## Each Rem's objectives

Each Rem has its own [objectives](./board.md#objectives), global and per project, the same way Rem does.

- **They steer only that Rem's self-work.** A Rem's self-work starts a ticket only when it advances one of that Rem's own open objectives, and its research looks for work on them. Rem's objectives, and other Rems' objectives, never pull its tickets, and its objectives never pull theirs, even when a ticket would help them. When the Rem checks its waiting tickets against its objectives, the check is shown only its own objectives and tickets and runs on its own chat model and accounts.
- **Global and per project.** Its global objectives steer every one of its projects. Each of its projects has its own section with its own objectives, which steer only that project's tickets and research, its **Level of effort** and how many threads it holds now against its share. **Ask Hamtaro** in a project's section has that Rem read the project and add three to five objectives to its own list, as **Ask Rem** does for Rem.
- **The same changes as Rem's.** You add, edit, move between global and a project, check off, reopen and remove them as for Rem, and the same [rules for what a Rem may write](./board.md#what-rem-may-write) apply to it.
- **Where you change them.** In the Rem plugin's side pane, pick the Rem's picture at the top of the pane (or of Rem's chat): **Objectives** then show that Rem's list, headed with its name, such as **Hamtaro's objectives**, with its projects' sections under it. With no Rem picked, the side pane shows every Rem's objectives together, each with its Rem's name tag (see [One Rem at a time](#one-rem-at-a-time)). On the phone, Rem's self-work page has a row of Rems at the top: pick one to see and change its objectives and its projects' levels of effort. `Raticode selfwork objectives --rem NAME` does the same from the CLI.
- **In the chat.** Tell a Rem what to focus on, such as "@Hamtaro focus on the trading engine's safety checks in auto-day-trading", and it changes its own objectives, not Rem's. Each Rem's reply sees only its own objectives.
- **Removing a Rem gives its objectives to Rem.** They join Rem's list and steer Rem's self-work from then on. Clearing the chat keeps every Rem's objectives, as it keeps Rem's. *Changed in Raticode 0.8.0; until then they were deleted with the Rem.*

## Who answers a message

Every message goes into the one shared chat. Rem reads new messages together, as before, and then decides who answers each one:

1. **You name a Rem.** `@Hamtaro` anywhere in the message, or a message that opens with `Hamtaro,`, goes to Hamtaro. Naming two Rems gives the message to both, and they reply at the same time.
2. **You reply to a Rem's message** with **Reply**: that Rem answers.
3. **You name a ticket** that's assigned to one Rem: that Rem answers.
4. **You name a project** that added Rems have, such as "add a dark mode toggle in auto-day-trading": Rem picks the Rem whose projects, description and objectives fit best. When several Rems share the project, it picks among them. A quick question, such as "how's auto-day-trading doing?", stays with Rem.
5. Everything else stays with Rem.

Rules 1 to 3 are plain code. A message they give to another Rem goes straight to that Rem as it's read: Rem takes no turn for it and asks no model anything, so routing it uses none of your usage. It goes there even while Rem is still replying to something else, as soon as the usual 10-second wait after your last message or keystroke is over (or at once with **Read now**). A message for Rem as well is read then too, and Rem answers it in a reply of its own beside the one it's writing. The same goes for any Rem: a second message for Hamtaro sent while Hamtaro is still replying gets its own reply beside that one, with its own **Cancel**, instead of waiting for it (see [How Rem reads your messages](./home.md#how-rem-reads-your-messages)). *Changed in Raticode 0.7.2.* Only rule 4 asks Rem's chat model, in one short call, and only for messages naming a project that added Rems share.

While your unread messages wait (see [How Rem reads your messages](./home.md#how-rem-reads-your-messages)), the waiting line names the Rems they go to and shows the first one's picture: *Hamtaro is waiting for you to finish typing* after `@Hamtaro …`, *Rem and Hamtaro are waiting for more messages* after `@Hamtaro @Rem …`, and *Rem is waiting…* when no message names another Rem. With no added Rems the line names nobody, as before.

When Rem hands a message on by itself, a small **Auto-routed to Hamtaro** line shows under your message before Hamtaro starts its reply. Rem posts nothing else and stops there. Several messages read together can go to several Rems, and each replies on its own, at the same time.

Sometimes Rem's routing call fails or names no Rem. A quick question then stays with Rem, and work goes to the first Rem in your Rems list that has the project. The line says so: **Auto-routed to Hamtaro, the first Rem with this project; Rem couldn't decide**.

### Send a message to another Rem

**Send to…** follows the **Auto-routed to** line under your message. It lists your other Rems, Rem included. Pick one, such as Pax, and the message goes to Pax alone: Pax answers it, the line changes to **Sent to Pax by you**, and the chat filtered to Pax shows it. **Send to…** stays under the line, so you can pick another Rem later.

- A reply the first Rem is already writing keeps going. Its own **Cancel** stops it.
- Picking Rem has Rem answer the message: at once when it's free, or in a reply of its own beside the ones it's writing.
- Rem has to have read the message first. Until then, name the Rem with `@` instead, or **Take back** the message and send it again.
- A Rem that already answered the message, or is answering it now, refuses it again: each Rem answers a message once.

Only you can send a message on. Rems can't, and neither can a script using an [agent token](../reference/headless.md#agent-tokens). On the phone, **Send to…** is under the same line and needs Raticode 0.8.0 on the computer. From a script, run `Raticode rem send-to MESSAGE_ID Pax`; `Raticode rem messages` lists the message IDs. *New in Raticode 0.8.0 and Raticode Mobile 0.42.0.*

Type `@` in the message box to pick a Rem: a list of matching names shows, and **Enter** or **Tab** completes the highlighted one, so `@Ha` becomes `@Hamtaro`. Arrow keys move through the list and Escape closes it.

## See what one Rem is doing

The pictures of every Rem lead the top of Rem's chat. With at least one added Rem, click one to show only that Rem's messages and the messages it was given; click it again, or another picture, to change the filter. It's the same choice as the side pane's and the settings pane's pictures (see [One Rem at a time](#one-rem-at-a-time)), and the [Conversations](./home.md#conversation-threads) pane then lists only the threads that Rem started or wrote in (*new in Raticode 0.7.2*). A picture pulses in its Rem's own colour while that Rem works on something or is replying, and shows how many things it's working on (see [Who is working](./home.md#who-is-working)); the pictures in the side pane and the settings pane do the same. Each of a Rem's messages shows its name and picture, and its task cards start under its name.

Messages are grouped by who wrote them. A run of messages from one Rem shares one name and picture, at the top of the run; whenever the writer changes, the next message starts a new run with its own. So Rem, Rem, Rem, Hamtaro, Rem shows Rem's name over the first three, Hamtaro's over its message and Rem's again over the last. A message a Rem's self-work posts, such as the objectives it set itself, is that Rem's, never Rem's. After you remove a Rem, its old messages keep its name and picture, even when Rem is the only Rem left.

Rem's own messages show Rem's picture the same way, the indigo rat from the top of the chat, never a generic icon. So do the line while Rem replies, a conversation thread's replies, the [Conversations](./home.md#conversation-threads) pane, and the heading of the side pane and the settings pane with Rem picked. This holds with no added Rems too. The phone shows Rem's picture beside its messages and the replying line as well. *Changed in Raticode 0.7.1 and Raticode Mobile 0.40.0; earlier versions showed a rat icon there for Rem.*

## Several Rems in one project

Rems in the same project keep out of each other's way:

- Each task works in its own [worktree](../studio/worktree-setup.md), never in the project's checkout.
- Finished work lands on the project's [landing branch](./home.md#changes-land-on-the-project-s-branch). When another Rem's work moved that branch first, the task's branch is rebased onto the new tip and checked again before it lands, so neither Rem's work is lost. A conflict comes back to the task to fix.
- Self-work of each Rem only starts tickets assigned to it.

## Which Rem owns a task

A task belongs to the Rem that made it, and its runs use that Rem's models and accounts and show its name. To give a task to another Rem, open it in the side pane and pick one in **Rem**, under **Project**. The menu lists every Rem, Rem first, and shows once you have added a Rem. **Save changes** gives the task's next runs, scheduled or started by hand, to that Rem; a run already going finishes as it started. The same works for one-time and repeating tasks, with `Raticode rem tasks edit TASK_ID --rem Cody`, or by asking in the chat, such as "give the nightly docs task to Cody". When you [remove a Rem](#each-rem-s-settings), its tasks go to Rem. *New in Raticode 0.8.0.*

## Which Rem made a commit

Raticode keeps its own record of which Rem made each commit of its tasks' work: when the review sees a task's worktree branch, it records the branch's commits with the Rem whose task made them, and when Raticode [lands the work](./home.md#changes-land-on-the-project-s-branch) it records the commits that reached the landing branch, under the IDs they have there after the rebase. Nothing goes into the commits: no line in the message, no trailer and no change of author. A commit made outside a Rem task, by you or a worker in another way, has no record.

- **In History.** [Source control's History](../studio/source-control.md#history) shows the Rem's name before the author on each recorded commit, such as **Cody**, on the computer and on the phone. Commits without a record show no name. A removed Rem's commits keep its name.
- **Ask Rem.** Ask "who had the better landing rate on dev last week, Rem or Cody?" and Rem looks it up without starting a worker (see [Quick answers](./home.md#quick-answers)): for each Rem, how many commits its tasks made in those days, how many landed (on dev, or on any landing branch) and the share that landed. Days are your computer's local days, by each commit's author time; a commit whose task never landed, such as a blocked or failed one, counts as not landed. A commit that was rewritten before landing, by a rebase or a repair, counts once.
- **From the CLI.** `Raticode rem commits landing --since 2026-12-01 --until 2026-12-07 --branch dev` prints the same numbers, and `Raticode rem commits list PROJECT` lists a project's recorded commits with their Rems. See [Rems from the CLI](../reference/cli-rem.md#rems).

*New in Raticode 0.8.0 and Raticode Mobile 0.42.0.* Commits from before this version have no record.

## Tickets and the board

Each Rem is its own assignee on the [board](./board.md). The **People** view lists every Rem with its projects, each ticket shows its Rem's picture, and a ticket's **Assignee** menu lists the Rems.

A Rem can file tickets for another Rem when you ask it to, such as "Hamtaro, file what you find as tickets for Pax". The ticket goes to that Rem's Backlog and waits for its usual approval and objectives rules. "Give REM-912 to Pax" moves a ticket that isn't running.

A ticket a Rem files, in chat or from its self-work research, goes to:

1. The Rem it names.
2. Otherwise the Rem its **What it's for** says its tickets go to. A sentence about tickets that says "for" or "to" another Rem names it, such as *Security reviews that create backlog tickets for Rem* or *Assign findings to @Pax*.
   A line under an added Rem's **What it's for** field shows how Raticode reads it: *Tickets it files go to Rem.*, or *No Rem named: tickets it files stay with it, or go to a Rem that has their project.* when no sentence names one. *Security review. File findings on the board; Rem fixes them.* names nobody, because it says who fixes them, not who the tickets are for. The line changes once the field saves, and a Rem you just added shows it when its settings open. The phone's **Rems** page shows the same line. *New in Raticode 0.8.0 and Raticode Mobile 0.42.0.*
3. Otherwise, for a project that isn't one of its own, a Rem that has that project.
4. Otherwise the Rem that filed it.

A ticket you add yourself without an assignee is Rem's.

## On the phone

Raticode Mobile shows each Rem's name and picture on its messages, grouped the same way, the row of pictures at the top of the Rem tab to filter the chat, each pulsing in its Rem's colour with a count while that Rem works, the **Auto-routed to** line, each added Rem's reply as it's written with its own **Cancel**, and `@` suggestions in the message box. On the board, each Rem is its own assignee with its picture. Settings per Rem are under **More › Desktop settings › Rems**, and each Rem's objectives are on Rem's self-work page, where you pick the Rem at the top. See [Several Rems on the phone](../mobile/rem.md#several-rems). A phone app from before this change shows every message as Rem's.

## One Rem at a time

With at least one added Rem, the Rem plugin's side pane starts with every Rem's picture, its name under it. Click one to see that Rem's work:

- **Self-work**: its Start or Stop button.
- **Objectives**: its own, global and for each of its enabled projects, with each project's level of effort and Ask.
- **Needs you**, **Working on**, **Coming up**, **Done** and **Archived tasks**: its tasks only.
- **Conversations**, in the pane on the right: only the threads it started or wrote in. *New in Raticode 0.7.2.*

Click the picked Rem again to show every Rem. Then each Rem's Start or Stop button shows with its name, every Rem's objectives show together under the same project sections (both Rem's and Hamtaro's objectives for a project they share sit in that project's section), and the task groups hold every Rem's tasks. Adding an objective, **Ask** and a project's level of effort belong to one Rem, so they wait until you pick it; checking off, editing or removing an objective works with every Rem shown and changes the Rem it belongs to.

Every objective and task carries a small name tag saying which Rem is responsible for it. Objectives stay grouped by project only, never by Rem.

The pictures in the side pane, at the top of Rem's chat and in a Rem's [settings pane](#each-rem-s-settings) are one choice: picking Hamtaro in any of them shows Hamtaro in all three.

