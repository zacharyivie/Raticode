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

- **Picture**: Rem's rat in one of eight colours.
- **Name**: one word. It's how you address it, such as `@Pax`. The box shows a random rat name, such as *Remy*, that no Rem uses yet; leave it blank and the new Rem takes that name. Each time you add a Rem, it shows another unused one. Once every name on the list is used, it adds a number, such as *Remy2*.
- **What it's for**: optional. The Rem reads it with every message, and Rem uses it to pick who gets a request.
- **Enabled projects**: a checklist of the projects open in Raticode. A project can be enabled for several Rems; the list shows who else has it.
- **Max threads**: how many tasks it may run at once, 1 to 16. Each computer's [worker limit](../reference/settings.md) still caps all Rems together.
- **Work** and **Chat**: the provider, model and effort for the tasks it starts and for its replies, as described below.

A new Rem starts with self-work off and Rem's accounts. Adding it opens its settings in the Rem plugin, with the new Rem picked.

## Each Rem's settings

Everything that belongs to one Rem, rather than to every Rem, is in that Rem's settings pane in the Rem plugin. Click the gear at the top right of Rem's chat, beside search and the **⋯** menu. The pane takes the threads' place in the side pane; the back arrow at its top brings the threads back, and so does leaving the Rem plugin. With the Rem plugin turned off in Settings › Plugins, a Rem's name in **Settings › Rem › Rems**, the board's **Self-work settings** and the other links still open the pane in the side pane, until its back arrow.

The Rems' pictures sit at the top of the pane, as they do in the chat and the side pane, and they are the same choice: pick Hamtaro here and the chat and the side pane show Hamtaro too. With no Rem picked, the pane asks you to pick one. With only Rem, it shows Rem's.

For every Rem, Rem included, the pane holds:

- **Self-work**: its switch, in the group's header, and **Max threads**, **Pull backlog tickets when threads are free**, **Approve its own backlog tickets**, the **Accounts** its self-work runs on, its **Limits** (tokens per session and per day, rate limit use and **Allowance use**: Off, Daily cap or Pace to reset), its timed windows and **When to stop**, as described on the [board page](./board.md#self-work). Each computer's [worker limit](../reference/settings.md) still caps all Rems together. Turning on **Approve its own backlog tickets** asks first: **Turn on** confirms and **Keep asking me** leaves it off. The CLI needs `--confirm-auto-approve` for the same.
  Its limits and its [self-work report](./board.md#the-report-when-self-work-stops) count only its own self-work, on its own providers and accounts: a Rem set to Codex reports and caps its Codex use, never the Claude Code use of another Rem. *Changed in Raticode 0.7.0.*
- **Projects**: the projects it works in on its own. A project can be enabled for several Rems. Each project's objectives and level of effort are in the side pane.

An added Rem's pane also has, first:

- **Name**, **Picture** and **What it's for**.
- **Models and accounts**: **Work** and **Chat**, the provider, model and effort for the tasks and self-work it starts and for its replies, in the same picker as a thread's. With **Same as Rem** ticked it follows Rem's settings, and the picker shows what that is; untick it to choose its own. A Rem whose chat has no provider of its own and Rem's chat has none either replies with its work selection. A model goes only with the provider it was chosen for: picking another provider starts on that provider's own default model, and a Rem set to Codex with no model of its own runs Codex's default model, never Rem's Claude model. Raticode clears a model saved for another maker's provider, such as a Claude model on Codex, when it starts. **Coding agent accounts** is per provider: **Same as Rem**, **Choose by usage** or a named account.
- **Remove**, at the end: its open tickets go back to Rem, running work finishes, and old messages keep its name and picture.

Settings that apply to every Rem stay in **Settings › Rem**: the Rems list and **Add a Rem**, Rem's default models and accounts, chat and threads, commits and landing, and the advanced settings. Settings › Rem no longer shows self-work's latest report; each report is still posted in Rem's chat when self-work stops.

Only you add, change or remove a Rem: in Settings and the Rem plugin, on the phone under **More › Desktop settings › Rems**, or with [`Raticode rem rems`](../reference/cli-rem.md#rems). Rem's chat can't change them, and Rems can't change any Rem's settings on their own.

## Each Rem's objectives

Each Rem has its own [objectives](./board.md#objectives), global and per project, the same way Rem does.

- **They steer only that Rem's self-work.** A Rem's self-work starts a ticket only when it advances one of that Rem's own open objectives, and its research looks for work on them. Rem's objectives, and other Rems' objectives, never pull its tickets, and its objectives never pull theirs, even when a ticket would help them. When the Rem checks its waiting tickets against its objectives, the check is shown only its own objectives and tickets and runs on its own chat model and accounts.
- **Global and per project.** Its global objectives steer every one of its projects. Each of its projects has its own section with its own objectives, which steer only that project's tickets and research, its **Level of effort** and how many threads it holds now against its share. **Ask Hamtaro** in a project's section has that Rem read the project and add three to five objectives to its own list, as **Ask Rem** does for Rem.
- **The same changes as Rem's.** You add, edit, move between global and a project, check off, reopen and remove them as for Rem, and the same [rules for what a Rem may write](./board.md#what-rem-may-write) apply to it.
- **Where you change them.** In the Rem plugin's side pane, pick the Rem's picture at the top of the pane (or of Rem's chat): **Objectives** then show that Rem's list, headed with its name, such as **Hamtaro's objectives**, with its projects' sections under it. With no Rem picked, the side pane shows every Rem's objectives together, each with its Rem's name tag (see [One Rem at a time](#one-rem-at-a-time)). On the phone, Rem's self-work page has a row of Rems at the top: pick one to see and change its objectives and its projects' levels of effort. `Raticode selfwork objectives --rem NAME` does the same from the CLI.
- **In the chat.** Tell a Rem what to focus on, such as "@Hamtaro focus on the trading engine's safety checks in auto-day-trading", and it changes its own objectives, not Rem's. Each Rem's reply sees only its own objectives.
- **Removing a Rem removes its objectives.** Clearing the chat keeps every Rem's objectives, as it keeps Rem's.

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

## Tickets and the board

Each Rem is its own assignee on the [board](./board.md). The **People** view lists every Rem with its projects, each ticket shows its Rem's picture, and a ticket's **Assignee** menu lists the Rems.

A Rem can file tickets for another Rem when you ask it to, such as "Hamtaro, file what you find as tickets for Pax". The ticket goes to that Rem's Backlog and waits for its usual approval and objectives rules. "Give REM-912 to Pax" moves a ticket that isn't running.

A ticket a Rem files, in chat or from its self-work research, goes to:

1. The Rem it names.
2. Otherwise the Rem its **What it's for** says its tickets go to. A sentence about tickets that says "for" or "to" another Rem names it, such as *Security reviews that create backlog tickets for Rem* or *Assign findings to @Pax*.
3. Otherwise, for a project that isn't one of its own, a Rem that has that project.
4. Otherwise the Rem that filed it.

A ticket you add yourself without an assignee is Rem's.

## On the phone

Raticode Mobile shows each Rem's name and picture on its messages, grouped the same way, the row of pictures at the top of the Rem tab to filter the chat, each pulsing in its Rem's colour with a count while that Rem works, the **Auto-routed to** line, each added Rem's reply as it's written with its own **Cancel**, and `@` suggestions in the message box. On the board, each Rem is its own assignee with its picture. Settings per Rem are under **More › Desktop settings › Rems**, and each Rem's objectives are on Rem's self-work page, where you pick the Rem at the top. See [Several Rems on the phone](../mobile/rem.md#several-rems). A phone app from before this change shows every message as Rem's.

## One Rem at a time

With at least one added Rem, the Rem plugin's side pane starts with every Rem's picture, its name under it. Click one to see that Rem's work:

- **Self-work**: its Start or Stop button.
- **Objectives**: its own, global and for each of its enabled projects, with each project's level of effort and Ask.
- **Needs you**, **Working on**, **Coming up** and **Done**: its tasks only.
- **Conversations**, in the pane on the right: only the threads it started or wrote in. *New in Raticode 0.7.2.*

Click the picked Rem again to show every Rem. Then each Rem's Start or Stop button shows with its name, every Rem's objectives show together under the same project sections (both Rem's and Hamtaro's objectives for a project they share sit in that project's section), and the task groups hold every Rem's tasks. Adding an objective, **Ask** and a project's level of effort belong to one Rem, so they wait until you pick it; checking off, editing or removing an objective works with every Rem shown and changes the Rem it belongs to.

Every objective and task carries a small name tag saying which Rem is responsible for it. Objectives stay grouped by project only, never by Rem.

The pictures in the side pane, at the top of Rem's chat and in a Rem's [settings pane](#each-rem-s-settings) are one choice: picking Hamtaro in any of them shows Hamtaro in all three.

