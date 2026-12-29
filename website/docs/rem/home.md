---
title: Rem's home and tasks
description: Talk to Rem in one ongoing conversation, hand it tasks, and see how worker threads and independent review check the work.
pageClass: docs-layout
---

# Rem's home and tasks

The rat-face **Rem** entry at the top of the sidebar opens Rem's home. It holds one ongoing conversation with Rem and the list of work Rem is responsible for. There is no thread picker.

- Rem answers simple questions itself.
- With [several Rems](./rems.md), each added Rem answers in the same conversation, and Rem hands it the requests that belong to it.
- For research, a code change or an errand, it starts a linked **worker thread**.
- Your own threads live in the [Rem pane](./chat.md).

<AppScreenshot name="rem-home" eager caption="Rem's home: the conversation in the middle, and under Coming up the scheduled tasks with their next run times." />

## Talk to Rem

Enter sends; Shift+Enter adds a line. While Rem waits to read your messages, Enter in the empty box is [Read now](#how-rem-reads-your-messages). While Rem replies, the progress line at the end of the chat says what it's doing. With Claude Code as the chat provider, the reply appears as it's written.

With [RT Computer Use live voice](./computer-use.md#start-live-voice) enabled, the sound wave next to **Attach files**, the wake word and your phone's **Talk to Rem** let you talk to Rem aloud. Each thing you say comes to this chat as a message, recorded as said aloud, and Rem's reply shows on the desktop bar too. Rem answers quick questions itself, hands anything to do on your computer to RT Computer Use's queue and starts a task for other work, as it does for typed messages ([Talk to Rem with live voice](./computer-use.md#talk-to-rem-with-live-voice)). Ask here to *"use RT Computer Use to …"* and Rem hands the instruction to RT Computer Use instead of doing it itself ([Ask Rem's chat to use RT Computer Use](./computer-use.md#ask-rem-s-chat-to-use-rt-computer-use)). *Feature Preview, new in Raticode 0.8.0.*

### Who is working

The top of Rem's chat shows every Rem's picture with its name, then **+**, which adds a Rem in **Settings › Rem › Rems**. There are no status words.

- While a Rem works on something, its picture pulses in that Rem's own colour: indigo for Rem, teal for a teal Rem, and so on. A number over the picture, white on a dark veil so it reads over any colour, says how many things it's working on: its own tasks running now or queued to start.
- A Rem that is replying in the chat pulses too, without a number.
- An idle Rem's picture is still and has no number.
- With reduced motion turned on in your system, the ring stays still instead of pulsing.
- Screen readers hear the count in words, such as "Cody, working on 2 things".
- With [several Rems](./rems.md#see-what-one-rem-is-doing), clicking a picture shows only that Rem's messages.

*Changed in 0.7.0.* Up to 0.6.2, the header showed Rem's rat face, with a green ring while it worked, and a status line such as "Working on 2 things" or "1 thing needs you". The side pane's heading showed the same line under Rem's name; now it shows the name only. What needs you still shows in the side pane's **Needs you** group and as the badge on Rem's sidebar button.

The desktop saves unsent text on this computer. After a restart, update or reload, only the text comes back. Attachments, screenshots and the message you chose with **Reply** stay in memory until you send or close the window.

*New in Raticode 0.8.1.* The main chat and each conversation you open have separate drafts. Start a reply, go back to the main chat and open another conversation. When you return, your text, files, screenshot and quote are where you left them. Choose **Reply** in the Conversations pane to open that conversation's draft with the selected message quoted. Your main chat draft stays as you left it. Sending clears only the draft you sent. **Clear history and tasks** removes all Rem drafts on this computer and leaves your own thread drafts alone.

Once Rem confirms the reset, the desktop opens a fresh main chat, even if you were writing in a conversation. If this computer couldn't finish removing local copies, choose **Retry cleanup**. You can keep writing in the new chat. Retrying keeps your new text and attachments. Raticode resumes cleanup automatically after a reload or when it detects that you cleared history in another desktop window.

**If a message didn't send**, choose **Try again** to resend it as it was. To change it, choose **Edit**. If the message box already holds text, a file, a screenshot, a quote or an edit, the failed message stays in the chat and your draft stays in the box. Send or clear the draft first, then choose **Edit** again. The empty box takes only the failed message's words, files, screenshot and reply link. Screenshots stay in memory until you send them or close the window. *New in Raticode 0.8.1.*

Rem's chat also keeps a copy of the last chat on this computer, so a new window or a restart opens on your recent messages and tasks at once, with **Updating…** at the top of the chat until Rem answers. You can type and send straight away; a message sent before Rem answers shows as sending and goes out as soon as it can. When Raticode can't reach Rem, the chat shows the copy under *Rem isn't connected. This is the chat as it was last time.* **Clear history and tasks** deletes the copy too. *New in Raticode 0.8.0.*

**Take back**, **Cancel**, **Send to…** and task edits, pauses and resumes change the chat as soon as you click. If Rem refuses one, for example because it has already read the message you took back, the chat puts things back the way they were and says why. *New in Raticode 0.8.0.*

### Replies

**Reply** under any message, yours or Rem's, links your next message to it. Replies gather under the message they reply to, the way posts and replies work in a Teams channel. *New in Raticode 0.7.0 and Raticode Mobile 0.39.0.*

- **One message, its replies folded under it.** The message you replied to, or that Rem answered, stays in the chat with **1 reply** or **3 replies** under it. Click it to open the replies below the message, in order; **Hide replies** folds them again. Replies start folded.
- **The newest 5 replies first.** Open replies show the 5 newest. When there are more, **View 3 older replies** above them shows the rest. Hiding the replies and opening them again shows the newest 5 again. A quote, search result or **Go to result** that jumps to an older reply shows them all. A paired phone still opens every reply. *Changed in Raticode 0.8.0.* Up to 0.7.2, open replies showed every reply.
- **Open a conversation to read and write in it.** Click the first message of a conversation, on its words rather than a link or button, or click **Open conversation** beside **3 replies**. The conversation then fills the chat's place: the first message, every reply with its files, tasks and quotes, and Rem's reply while it's being written. It opens at the newest message and follows new ones until you scroll up. The message box says *Message this conversation*: what you send goes in this conversation without replying to any one message (Rem reads it as a reply to the first message). **Reply** under a message still replies to that one. The arrow at the top left goes back to the chat where you left it. Reading an open conversation marks its thread read, as reading open replies does. *New in Raticode 0.8.0.*
- **Hide replies at the end too.** Open replies end with a second **Hide replies** under the last one, so a long conversation closes without scrolling back up. It puts you back on **3 replies**, scrolled into view. *New in Raticode 0.7.1.*
- **What's in the replies, at a glance.** Above that button, the message lists the 3 tasks its replies heard from most recently, newest first, one short row each with where the task stands now, such as **Working** or **Done**. Under them are the files those tasks' messages link or attach, and the files Rem's own answers in the conversation link, as small chips: the newest 6, each file once however often it was linked. Older tasks and their files stay in the conversation. When there are more, **7 more tasks** under the tasks and **4 more files** open the conversation, which shows every task card and file. Under the files, one row holds **Show previews**, **4 more files**, **3 replies** and **Open conversation**, and wraps onto a second line when the chat is narrow. Click a task to open it. When the message is itself a task's card, the card shows that task as it is now, and its files count as shown. *Changed in Raticode 0.8.0.* Up to 0.7.2, the message listed every task and file.
- **Files as chips, tasks on one line.** In Rem's chat, an open conversation and the Conversations pane, the files a message links show as small chips with the file's name and a tiny picture or file-type icon. Click a chip to preview the file; a picture opens in the message's picture viewer. **Show previews** beside the chips, or in the row under a conversation's files, shows them as full tiles, with an HTML report's **Preview** and **Open**, and **Hide previews** folds them back. A task's card is one line: its icon, title and where it stands, then **Open thread**, **Review** and **Go to result**. The arrow at its end shows the task's Plan, Work, Check and Report steps and how long it has run. *Changed in Raticode 0.8.0.* Up to 0.7.2, every file showed as a tile and every task card showed its steps.
- **Your reply and Rem's answer stay together.** A reply to a reply joins the same group. Rem's answer to your reply goes in the group too, with any tasks it starts and files it sends, whichever Rem answers. When you send a reply, its group opens so you see it.
- **Answered messages move down.** A message with replies sits where its newest reply is, so one that gets a new reply or task update moves to the end of the chat, with its replies.
- **Quotes only inside replies.** A reply shows the message it answers above it, with who wrote it and its first words, only once its group is open. Click that quote to jump to the whole message: it scrolls into view and is marked for a moment, and earlier chat loads first when it's further back. Messages in the chat itself show no quote. A reply to a message that's no longer in the chat stays where it was, on its own. In an open conversation, a reply to its first message shows no quote, since that message is at the top. Clicking a quote there scrolls to that message when it's in the conversation, and otherwise goes back to the chat at that message.
- **Every prompt Rem answers becomes a conversation thread.** Rem's answer to a message you send goes in that message's replies, whichever Rem answers, with any tasks it starts and files it sends. Your message then shows those tasks and files on the outside, with **1 reply** under it. A message you sent from this window opens its replies when the first answer arrives, so you see it. *Changed in 0.7.0.* Up to 0.6.2, Rem's answers stayed in the chat itself.
- **A task keeps one conversation thread.** Every message about a task goes in the thread the task already has: its **Started** card, a *Scheduled* card, *I'm checking the saved thread and results so I can pick up where it stopped.* after a restart, its updates, and *Started again with new instructions.*, *Checking the work again.* or *Resumed.* when a later message of yours starts it again. *New in Raticode 0.8.1.* Its worker's [@You messages](#updates-while-a-task-runs) go there too. Starting an old task from a new message is fine: Rem's answer stays in your new message's thread, and the task's own thread gets the new message, shows as unread, moves to the top of **Conversations** and shows its spinner while the task runs. A new task's thread is the message you asked in. Raticode decides this, not Rem's model. *New in 0.7.0.*
- **Rem starts threads only for its own new work.** The only Rem messages that start a conversation thread of their own are the cards of new tasks [self-work](#work-rem-starts-on-its-own) starts, or other work with no message behind it, such as a task started from the board; later messages about that task go in its replies.
- **One thread per objective for self-work.** Every task [self-work](#work-rem-starts-on-its-own) starts toward one of your [objectives](./board.md#objectives), whether a ticket, a research round or a ticket started again, goes in that objective's one conversation thread, named after the objective, with each task's updates. Self-work toward no objective, such as ranking a backlog, goes in one thread per Rem named **Other self-work**. So a busy session adds a few threads, not one per task. The first card of an objective's self-work starts its thread, and each later card goes in its replies and moves the thread to the top as unread. A ticket you move to **In progress** yourself is your work and keeps a thread of its own. Threads self-work started before this stay as they are. In the chat, the first message of each of these threads has a line above it naming what the thread serves, such as *Self-work · Improve UX quality across Raticode* or *Self-work · Other self-work*. It shows the thread's name in **Conversations**, so a name you give it there shows too. Click the line to open the conversation. *New in Raticode 0.8.0.*
- **Several tasks, one message each.** When Rem starts or schedules several tasks at once, its answer is a message of its own and each task follows in its own message with its card, such as *Started Fix the login.*, all in your message's replies. A reply to one of them is about that task alone. A single task's card carries Rem's answer.

When a task finishes, Rem's update is a reply to the message that started it: the card Rem posted when the task started, for work you asked for and for [work Rem starts on its own](#work-rem-starts-on-its-own). It goes in the task's conversation thread, with that card, and the thread moves down to where the update is and shows the task as it is now. Open its replies and click the update's quote to read that start message, so you can tell which update belongs to which request. The link is made by Raticode, not by Rem's model, and it shows on a paired phone too. *New in 0.7.0.*

The other way works too: once the task has finished and its update is in the chat, the start card ends with **Go to result**. Click it, or Tab to it and press Enter, to jump to that update; its replies open, and it scrolls into view and is marked for a moment, like a quote's message. The button isn't there while the task is still running, including while it fixes what its review found. When one run posted more than one update, such as a run that needed you and then finished, it goes to the newest. The jump doesn't animate, and with reduced motion turned on in your system the mark stays still for a moment instead of fading. A paired phone shows **Go to result** on the card too, beside **Open work thread**; tapping it scrolls the chat to the update. On the phone it needs a computer with Raticode 0.7.0 or later and Raticode Mobile 0.39.0 or later. *New in 0.7.0.*

### Conversation threads

While the Rem plugin fills the main area, **Conversations** in the right pane lists the 60 most recently active threads and your pins. A thread starts when a message gets a reply or a new task posts its first card. *New in 0.7.0.*

- **Search conversation names** looks through all saved threads, including older ones you haven't pinned. Type part of a name, such as *Lighthouse*. It checks the name you gave the thread or, if you haven't renamed it, the objective name or the name taken from the first message. **Mine** and the Rem you picked both apply. Click **Show more matches** for the next 30, or click a match to open it in the pane without moving the chat. **Back** returns to the results. Clear the search to return to the same filtered list. To find words inside messages, use **Search chat**. *New in Raticode 0.8.0.*
- **Every thread a task card starts is listed, even before anyone replies.** A new task's card that [self-work](#work-rem-starts-on-its-own) posts, such as *Started … while you were away*, shows at once with **0 replies**, its spinner while the task runs, and its Rem's name and picture. It pins, renames and marks read like any other thread. *New in 0.7.0.* From Raticode 0.8.0, self-work's cards gather in one thread per objective, named after it, and one **Other self-work** thread per Rem; renaming one to an empty name brings back the objective's name. *Changed in Raticode 0.8.0.*
- **Who took part, at a glance.** Under each thread's name, the pictures of every Rem that wrote in it overlap left to right; past three, the last place shows **+N** for the rest, and hovering names them all. A pill names who started the thread, the author of its first message: **You**, or that Rem's name. Then comes the number of replies, and the thread's time sits at the right of its name. *New in 0.7.0.*
- **The same colours as the rest of the Rem plugin**, in light and dark mode, with roomier rows, a soft tint on the row you hover, and the thread you opened last marked in the list. **Back** returns the keyboard focus to that thread. *New in 0.7.0.*

- **Newest activity first.** A thread moves to the top whenever it gets a new message, from you, Rem or a task.
- **Pinned, For you, Unread and Read**, as Rem threads are grouped. A thread is unread when a message other than yours arrived since you last read it. Threads that were already there when this list arrived start read.
- **For you** sits above **Unread** and holds the unread threads you're part of: ones you started, and ones you've replied in. Unread threads you never wrote in, such as a self-work card no one answered or a thread only Rems wrote in, stay in **Unread**. Once you read a For you thread it moves to **Read** like any other; when it gets a new message, a task update or a restart of its task, it comes back to **For you**, not **Unread**. Your first reply in a thread makes it yours from then on. **Mark all read**, on the first of the two sections shown, clears **For you** and **Unread** together; a pinned thread stays in **Pinned**. The computer decides which threads are yours, so a paired phone lists the same ones. *New in Raticode 0.7.1.*
- **Mine filters the list to threads you're part of.** Click **Mine** at the top of the pane to list only the threads you started or replied in, read or not, in the usual sections: your pinned ones in **Pinned**, your unread ones in **For you** and the ones you've read in **Read**. Click it again to turn off the filter. Closed sections stay closed either way, and **Mark all read** counts only the threads listed. **Mine** stays on on this computer, after you open a thread or restart Raticode, until you turn it off; when it leaves nothing to list, the pane says so and offers **Show every conversation thread**. Tab reaches it from the keyboard, Enter or Space turns it on and off, and a screen reader reads it as a toggle button, pressed or not. A paired phone has its own **Mine**. *New in Raticode 0.7.2.*
- **The Rem you picked lists its threads.** With [several Rems](./rems.md#see-what-one-rem-is-doing), clicking a Rem's picture at the top of the chat lists only the threads that Rem started or wrote in, under *Showing Hamtaro · Show everyone*; with **Mine** on as well, only those of them you're part of. **Show everyone** there, or clicking the picture again, lists every thread. *New in Raticode 0.7.2.*
- **Click a section's header to close it.** **Pinned**, **For you**, **Unread** and **Read** each close and open from their header; a closed section keeps its count and its **Mark all read**, and its arrow points sideways. Closed sections stay closed on this computer, after you open a thread, show Rem threads or restart Raticode, until you click the header again. *New in Raticode 0.7.1.*
- **Reading a thread's replies in the chat marks it read.** When a thread's replies are open in Rem's chat and on screen, in a Raticode window that is visible and focused, the thread is marked read, just as opening it in the pane does. That covers replies you open with **N replies**, the ones the chat opens for you after you send a message from that window, and a jump into a thread from a quote, a search result or **Go to result**. Each new message marks it once. A hidden or minimized window, or one in the background, doesn't count. **Mark as unread** from the **⋮** menu stays until the thread's next new message, even while its replies are open. *New in Raticode 0.7.1.*
- An unread conversation stays unread until its newest message appears on screen. If the messages fail to load, click **Retry**. You can also go **Back** while they load and read the thread later. *Fixed in Raticode 0.8.0.*
- **Mark as read** and **Mark all read** work without opening a conversation. They mark each thread through the last message the list knew about. If Rem replies before the computer finishes marking it, the new reply stays unread. If you've already read the reply on another device, a delayed request won't make it unread again. *Fixed in Raticode 0.8.0.*
- **A spinner** shows beside a thread while any of its tasks is queued or running; otherwise a blue dot marks new activity.
- **New replies show in the chat too.** While a thread is unread, its **3 replies** under the message in Rem's chat has the same blue dot, and a screen reader names it "3 replies, new". The dot goes when the thread is marked read, whether you read its replies in the chat, open it in the pane or choose **Mark as read**. *New in Raticode 0.7.1.*
- **Pin, rename and mark read or unread** from a thread's **⋮** menu. An empty name goes back to the first words of the thread's first message, or to the objective's name for a self-work thread. Your pins, names and read marks are kept on this computer and show on a paired phone too.
- If you leave the name unchanged, **Save** closes the editor without sending anything. If you and your phone save different names, the first save wins. The editor keeps your draft and shows the saved name. Choose **Replace** to use your draft or press **Esc** to keep the saved name. If saving fails, you can retry without retyping. *Changed in Raticode 0.8.0 and Raticode Mobile 0.42.0. Update both apps for conflict protection.*
- **Read only.** Click a thread to read its first message and every reply in the pane; Rem's chat jumps to it too. The thread opens at its newest message, and follows new ones until you scroll up; scroll back to the end and it follows again. **Back** puts the list where you left it. *Changed in Raticode 0.8.0.* Up to 0.7.2, a thread opened at its first message. There is no message box in the pane. **Reply** under any message there, or **Reply** at the end of the thread for its first message, puts that message's quote in Rem's message box in the main area and the cursor after it, so you type your reply there.
- **Load earlier replies.** In the Conversations pane or the full conversation, scroll up to the first message. If some replies are missing, click **Load earlier replies** below it. Your current reply stays in place. Scroll up to read the earlier replies and repeat until you reach the first one. *New in Raticode 0.8.1.*
- **Messages look as they do in Rem's chat.** Rem's words show formatted, with bold, lists and links, and file paths and ticket keys you can click. The files a message links to show as chips under it, with **Show previews** for tiles, and a task's line under its message opens that task. A long message shows its first part and **Show more**; **Show less** folds it again. *New in Raticode 0.7.1.*
- In **Conversations**, your attachments appear under your messages and files Rem sends appear under its replies, even without text. Click an attachment to preview it or a file Rem sent to open it. If Rem also links to the file, it appears only once below the reply. Missing files appear under **No longer available**. *New in Raticode 0.8.0.*
- **Rem threads are one click away.** The list button at the top of the pane shows Rem threads; opening a work thread from a task card does too. The **Show conversations** button at the top of Rem threads, or opening the Rem plugin again, brings the conversations back. The `Raticode rem conversation-thread` command pins, renames and marks threads from the [CLI](../reference/cli-rem.md#rem-s-chat).

Rem's chat provider, model and effort are set in **Settings > Rem > Models and accounts**: **Rem chat provider**, or the **Default provider** when it has none of its own. A model left on **Automatic** there uses that app's **Default model** from **Settings > Providers**, and the app's **Default effort** applies until you pick an effort. A model or effort Settings > Rem names wins. See [Which default wins](./providers.md#which-default-wins).

When that app can't run on this computer, Rem's welcome screen explains why in place of its suggestions. For example, *Rem's app, Codex, isn't installed on this computer. Choose another in Settings › Rem.* **Open Settings › Rem** goes straight to the provider setting Rem uses. If your saved app needs you to sign in, Rem points you to **Settings > Providers** without offering a switch.

If your saved app is missing or turned off, Rem offers the first ready app in the order shown in **Settings > Providers**. Pressing **Use Claude Code**, for example, saves Claude Code as **Rem chat provider**, or as **Default provider** if Rem's chat has no provider of its own. It also resets that setting's model and effort to **Automatic**. Nothing changes until you press the button.

*Changed in Raticode 0.8.0.* Rem skips apps it knows need sign-in. If every alternative needs sign-in, the welcome screen keeps **Open Settings › Rem** and leaves out the **Use** button.

When no coding app on this computer is installed and turned on, there is no other app to choose, so the welcome screen reads *No coding app is ready on this computer. Rem needs one, such as Claude Code or Codex, installed and signed in.* Its **Open Settings › Providers** button opens Settings > Providers with the **Not installed** group open. In Settings > Rem, the saved app stays chosen with a label such as **Codex (not installed)** or **Codex (turned off)** and a warning under the list, instead of showing another app in its place. With no app ready, that warning drops *Choose another app* and only links to Settings > Providers.

Rem's chat rules are the same on every reply, so they travel as the system prompt and only your message, the chat history and records change from one reply to the next. Claude Code reads them from a private file for that one reply. Other providers get them at the top of the prompt.

### What a reply can contain

| Part | What it does |
| --- | --- |
| **Show more** | Long replies fold to a preview. Rem's newest message starts open. |
| **Details** | An expandable section with tables, task lists, code and simple charts. |
| Suggested replies | Up to three you can tap. |
| Task card | One line with the task's type, phase and checks, and **Open thread**. The arrow at its end shows the task's steps. Under the newest update about a finished task: **Open report**, **Retry review** and **Run again**. |
| Files | Rem can send you files, such as a saved report. |

A task update's message is a few sentences, at most 700 characters, and a chat reply's is at most 4,000. If Rem writes more, the message stops after the last full sentence that fits and the rest opens **Details**. If Rem can't write a task update at all, for example because its provider is down, the update shows the opening of the task's result, with the rest of the result under **Details**.

### Quick answers

*New in Raticode 0.6.0.*

Rem answers factual questions about your own work in the chat, without starting a worker thread. While it writes the reply it can ask Raticode to look something up, and the progress line says what it is reading, such as "Checking the project's Git status".

| You ask | Rem looks up |
| --- | --- |
| "What did my notes say about the launch?" | Your [Second Brain](../knowledge/second-brain.md): matching passages and their note paths, then one note in full |
| "What's changed in the shop project?" | That project's branch, changed files and last 10 commits |
| "Why did the nightly report task fail?" | The task's full request, checks and its last 5 runs, with results and errors |
| "What happened with the login fix last week?" | Finished one-time tasks whose title or summary has those words, newest 20 first, optionally in one project |
| "Which thread did I plan the invoice export in?" | Your threads and Rem's task threads whose title or project folder has those words, newest 20 first, optionally in one project |
| "Where is REM-12?" | The [board ticket](./board.md) with its description and latest timeline entries |
| "Did last night's workflows pass?" | Recent [workflow runs](../studio/runs.md), with their status and errors |
| "Who had the better landing rate on dev last week, Rem or Cody?" | Each [Rem](./rems.md#which-rem-made-a-commit)'s commits, how many landed and its landing rate, for a range of days, optionally in one project. *New in Raticode 0.8.0.* |
| "What does the table at the end of this file say?" | The rest of a file you [attached](./attachments.md#text-files-in-rem-s-chat), 24,000 characters at a time, or the part where some words first appear |

- Lookups only read. Rem can't change anything through them, and no shell or model runs for them.
- They reach only what Rem already uses: projects in Rem's list, the Second Brain when it's on for Rem, Rem's own tasks, the global board and files attached in Rem's chat.
- Rem is told to name the note, commit, task or run its answer came from, to start a task for real work, and to start one for questions a lookup can't answer.
- One reply makes at most two rounds of reads, with up to four lookups each.

#### Which tasks Rem's chat sees

To keep replies quick, the chat doesn't send Rem every task it ever ran:

- Tasks still in play are listed in full: running, queued, scheduled, repeating, paused, waiting for another task, and ones that need you, including failures you haven't dismissed. Only the first 800 or so characters of each request are shown, and the first 300 or so of the worker's latest result. A running task's checks are counted rather than listed. Rem is told to read the whole task before it changes one.
- Finished one-time tasks, including failures you dismissed, appear in one line each, and only those that finished in the last 24 hours, at most the 30 newest. The 10 newest come with their summary, the others with their title only. Rem is told how many more there are.
- For an older task, Rem searches finished tasks by words from their title and summary, then reads the one it needs. Follow-ups and retries still work on a task the chat no longer lists.

New in 0.6.0. In 0.6.0, Rem sees every task until cleanup removes it, 30 days after it finished. *Changed in 0.7.0.* Up to 0.6.2, Rem sees all 30 newest finished tasks with their summary, every running task's checks and 1,000 characters of each result.

#### Which threads Rem's chat sees

Rem's chat doesn't send Rem every thread either:

- Of your own threads, global ones and those in the open projects, Rem sees the 10 you updated most recently, and how many there are in all.
- Of the task threads linked from its chat, Rem sees the 15 that best match your message, and how many there are in all.
- Rem reads what a task thread says only when the thread bears on your message: the thread of the message you replied to, a thread your message was queued after, or one whose title or request has a word from your message that few other messages or threads use. It reads at most two that way, the last 6,000 or so characters of each, without its own instructions to the worker, which the task already holds. Any other thread, or the rest of one, it reads when it asks to.
- For any other thread, Rem searches all of them by words from the title or project folder. Reading a task thread Rem already knows still works whether or not it's listed.
- The same limits apply when Rem answers a worker's question or decides how a conversation task went.

New in 0.6.0. In 0.6.0, every reply carries all of those threads and up to 60 task threads. *Changed in 0.7.0.* Up to 0.6.2, Rem sees 25 of your threads and reads up to three task threads of 12,000 characters on almost every reply.

#### What Rem's chat sees of earlier messages

Rem sees the last 60 messages of the chat. Your messages and Rem's replies are whole. Rem's own notices, such as task updates, Started cards and self-work reports, show only their first 240 or so characters, and a task card shows only which task it is and where it stands; the task list has the rest. When Rem needs a whole notice it reads it again by itself.

Inside a reply's request, Rem names tasks, runs, threads, tickets and memories by short handles such as `T7`, and Raticode turns them back into the real IDs before it acts. You never see the handles.

*Changed in 0.7.0.* Up to 0.6.2, every notice came whole, with the task's title, tickets and thread, and every ID in full.

### If a reply fails

If Rem can't finish a reply, for example because its provider kept failing, it changes nothing and says so. Your message stays in the chat. When it was text you typed, here or on the phone, it also appears under the error as a suggestion: tap it to put it back in the message box, then send. A message with attachments has to be sent again with them.

Before showing an error, Rem tries a failed provider call once more on its own, a couple of seconds later. Problems that trying again can't fix are shown at once: being signed out, a billing or usage limit, or an unknown model. The error names the provider and gives its reason in plain words, such as "Claude Code stopped with this error: …", and adds "Trying again once didn't help." (or "twice") when it did retry. A provider that's temporarily overloaded or unreachable is retried a few more times, as before.

When the provider doesn't answer a chat reply within its 3 minutes, Rem waits a few seconds and asks again, up to 2 more times, before it shows the error. With Claude Code, a reply that stops sending anything for 30 seconds while it's being written counts as timed out too, and Rem asks again at once instead of waiting out the 3 minutes (*changed in 0.8.0*). While it waits, the chat says so where Rem's progress line usually is, on the desktop and on a paired phone, for example *Rem timed out waiting for Claude Code. Retrying (attempt 2 of 3)…*. A temporary provider problem shows a similar line, *Rem hit a temporary problem with Claude Code. Retrying (attempt 2 of 3)…*, and any other retried failure says *Rem got an error from Claude Code*. The line is never a message of its own: it goes back to Rem's usual progress line as soon as the provider starts answering, and it's gone when the reply or the error arrives. Text from the failed attempt is cleared, so you don't see half a reply. Stopping Rem's reply, for example with **Clear history and tasks** or by quitting Raticode, never brings another try. Task updates and Rem's answers to workers keep the single quiet retry. *New in 0.7.0.*

When Rem has already used its reads and still wants more, it's asked once more to answer from what it has, instead of failing.

When a task change in Rem's answer can't be applied, for example because it names a task ID that isn't one of your tasks, Rem asks its model once more. That second request says which change was wrong and lists the task IDs it can use, along with the real task whose ID starts the same way. If the second answer still has the problem, Rem leaves out only that change, does everything else, and ends the reply with what it left out and why, such as "I couldn't apply one task change, so I left it out: the follow-up for task … named a task that isn't in your list." The same happens when one change fails as Rem applies it, for example because the task was deleted meanwhile: the other changes still go ahead. *Changed in 0.6.2.* Before this, one bad task change failed the whole reply with "I couldn't finish that request, so I didn't change anything. Rem proposed a change to an unknown task."

Rem's model answers in a set format that also says what to start or change. When an answer comes back in another form, Rem asks once more and shows the model what it wrote. If the second answer still isn't in that format, the chat shows it as Rem's reply and ends it with "I didn't start or change anything with this reply." Only an answer that came back empty, or stopped before it said anything, still ends in an error that says which of the two happened. Changed in 0.6.2: Raticode 0.6.1 shows "I couldn't read my own reply to that request" for every answer in another form, and asks again without showing the model what it wrote.

### How Rem reads your messages

Rem doesn't answer each message the moment it arrives. It waits until you've finished, then reads everything you sent together, the way a person would. *New in Raticode 0.7.0 and Raticode Mobile 0.39.0.*

- **Rem waits 10 seconds after your last message.** Each new message starts the 10 seconds again. While Rem waits, the chat and the phone say how long is left where Rem's progress line usually is, such as *Waiting for more messages · reading in 7 s*.
- **Read now skips the wait.** **Read now** beside that line has Rem read every unread message at once, still together, instead of when the seconds run out. The press shows at once: the line changes to *Reading your messages…* and your messages get their double check while the computer catches up. If the computer can't read them, the waiting line comes back with the reason. It's on the desktop, in the phone's chat and in its voice panel, and `Raticode rem read-now` does the same from a script. On the desktop, Enter in the empty message box presses it too, so pressing Enter twice sends a message and has Rem read it at once; the hint under the box says *Enter to read now* while it does. Once you type, Enter sends as usual. An Enter pressed right after sending, before **Read now** appears, still counts (*new in Raticode 0.8.1*). While Rem is replying, Rem reads them at once too and answers them in a reply of its own beside the one it's writing (*Changed in Raticode 0.7.2*; 0.7.1 left them for after that reply). A message for another of your [Rems](./rems.md#who-answers-a-message) alone, such as `@Hamtaro …`, still goes straight to it. On the phone it needs a computer with Raticode 0.7.0 or later. *New in Raticode 0.7.0 and Raticode Mobile 0.39.0.*
- **Typing or dictating keeps Rem waiting.** Pressing keys in Rem's message box, on the desktop or a paired phone, or dictating into it, holds Rem back and the line says *Waiting for you to finish typing…*, with no countdown (with [several Rems](./rems.md#who-answers-a-message), it names the Rems your messages go to, such as *Hamtaro is waiting for you to finish typing…*), since each keystroke starts the wait again. The 10 seconds count from your last keystroke or the last moment dictation was listening.
- **A draft you left alone doesn't hold Rem back.** Only keys you press and dictation that's listening count as typing. When no key has been pressed for 5 seconds, Rem treats you as done, even with half a message sitting in the box, and reads your messages 10 seconds after your last activity.
- **All unread messages are read at once.** Rem gets every message it hasn't read yet in one go and decides what they need together: two messages can become one task, one message can start several tasks, and a message may need only a short answer. A quick follow-up joins the message before it, so "Report how this project works" followed by "The Raticode project" becomes one task to report how the Raticode project works.
- **Read marks.** A message Rem hasn't read yet shows a single check (*Sent, not read yet*). Once Rem reads it, the check turns double (*Read by Rem*), on the desktop and the phone.
- **Change a message before Rem reads it.** While a message you typed still shows a single check, **Edit** and **Take back** sit under it, on the desktop and the phone. **Edit** puts its words, files and the message it replied to back in the message box, ahead of anything you'd already typed there, which stays after them, and the box says *Editing a message Rem hasn't read. Sending replaces it.* When you send, the edit takes the old message's place among your unread messages and the 10 seconds start again; Rem never sees the old wording. **Take back** removes the message from what Rem will read and puts its words, files and reply link back in the message box the same way, so nothing is lost. Once Rem has read the message, both go away, and a late Edit or Take back is refused with *Rem has already read this message. Cancel the reply to change it.* To change it then, [cancel the reply](#cancel-a-reply) and use **Edit** there. An edit you started before Rem read the message says the same above the message box and won't send; **×** sends your text as a new message instead. Messages Raticode sends for you, such as a request queued behind tasks, have neither. On the desktop, the Up arrow in an empty message box does what **Edit** does for your newest message that shows it, including one whose reply you cancelled; with text, files or a screenshot in the box, or nothing to edit, the arrow works as usual (*new in 0.7.0*). From a script, `Raticode rem say --replaces ID` sends an edit and `Raticode rem take-back ID` takes a message back and prints its text. On the phone they need a computer with Raticode 0.7.0 or later; with an older computer the phone shows neither. *New in Raticode 0.7.0 and Raticode Mobile 0.39.0.*
- **Editing on two devices.** If you edit the same unread message on your phone and computer, Rem keeps the first edit it receives. If you take the message back first, it stays out of the queue. The other device explains what happened and keeps your draft. If you already clicked **Send**, click **Edit** under *Didn’t send* to recover it. To send it as a new message, click **×** if the editing notice is still there, then **Send**. *Changed in Raticode 0.8.0 and Raticode Mobile 0.42.0.*
- **Replies show what they answer.** When Rem read several of your replies together, each answer carries a reply banner for every message it answers, the same banner you see on your own reply. An answer that covers two messages, such as a follow-up joined to the message before it, shows both. A message that needs its own answer gets a separate one with its own banner. Like every quote, the banners show inside a group's replies only (*changed in 0.7.0*).
- **Rem answers each batch as soon as it's ready.** Messages you send while Rem is replying wait, unread, for the same 10 seconds, then Rem reads them together and starts answering them at once, in a reply of its own beside the one it's still writing. It doesn't wait for that reply to finish. Each reply has its own progress line, the reply as it's written and its own **Cancel**, on the desktop and the phone; while more than one runs, each line quotes the message it answers. Each answer goes in the replies of the messages it answers, whichever finishes first, and an answer that arrives after messages you sent later also shows a reply banner for its message. Each of your [Rems](./rems.md#who-answers-a-message) does the same: a message for Hamtaro sent while Hamtaro is still replying gets a reply of its own beside that one, under Hamtaro's name. Each Rem writes up to 5 replies at once; a batch ready beyond that waits until one of them finishes. A reply knows which of your earlier messages another reply is answering, so it doesn't answer them or start their work twice. When nothing is unread, Rem stays quiet until your next message. *Changed in Raticode 0.7.2.* Up to 0.7.1, messages sent while Rem replied waited until that reply was done.
- No model is asked anything while Rem waits: the wait is part of Raticode itself, not something the model decides. Messages Raticode sends for you, such as a workflow's [Rem prompt](../nodes/rem-prompt.md) or a request queued behind other tasks, are read straight away and on their own.

While Rem replies, the chat and the phone show what it's doing: "Reading your message" while it gathers the request's context, then "Responding to your message" while its model works on the answer, until the reply starts to appear. When Rem read several messages together, they say "Reading your messages" and "Responding to your messages". (Changed in 0.7.0: Raticode 0.6.2 shows "Thinking about your message" while the model works, and 0.6.1 shows "Reading your message" for both.) With many tasks and a long chat, each of those steps can take up to half a minute.

### Cancel a reply

While Rem reads or thinks about your message, including while it waits to retry its provider, a small **Cancel** sits beside its progress line, on the desktop and on a paired phone. Use it when you sent something you didn't mean to, or when Rem seems stuck.

- Rem stops its provider call and any retry it was waiting for, and the chat is free at once.
- Your message stays in the chat, and Rem's reply to it says *Cancelled.* When it was text you typed, the message also appears under that note as a suggestion: tap it to put it back in the message box, then send.
- **Edit** under your message lets you fix it and send it again. It puts the message back in the message box, with its attachments and the message it replied to, and the box says *Editing your message*. When you send, the edit takes the place of your message and its *Cancelled.* note, and Rem answers the edit. **Edit** shows only under your last message whose reply you cancelled; once you send anything else it goes away, and **×** on the box's notice sends your text as a new message instead. Both copies stay saved, but the chat and its search show only the edit. A paired phone has the same **Edit** under the message, and its message box says the same notice with the same **×**. The message's files come back as tiles you can remove, and the edit sends the computer's own copies of them, so nothing uploads again. *New in 0.7.0.*
- Cancel stops the reply to all the messages Rem was reading; **Edit** shows under the last of them. While Rem writes several replies at once, each has its own **Cancel**, which stops that reply alone; the others carry on. *Changed in Raticode 0.7.2.*
- Cancel goes away once Rem starts acting on its answer, such as starting a task, changing the board or opening a project. From then on the reply finishes, so nothing Rem started is undone. Use the task's own **Stop** for a task that's running.
- Tapping Cancel just as the reply arrives does nothing: the reply stays.
- From a script, `Raticode rem cancel-reply` does the same. See [Rem from the CLI](../reference/cli-rem.md).

On the phone, Cancel and Edit need a computer with Raticode 0.7.0 or later and Raticode Mobile 0.39.0 or later. With an older computer the phone doesn't show **Edit**. *New in Raticode 0.7.0.*

### Ticket pills

A [board ticket](./board.md) key such as `REM-5` shows as a pill with the ticket's status mark, key and current title. Click it, or Tab to it and press Enter, to open the ticket on the global board.

- A task card lists the tickets its task created, worked on or changed as pills. Each of those pills also names the [project](./board.md) its ticket is assigned to, or says **No project**. The task's details list the same tickets under **Tickets**. *Project on the card: new in 0.7.0.*
- In a table, a ticket shows only its key, as a link, so the column stays narrow. It opens the ticket the same way. Hover over it to see the title and status; screen readers read them too.
- A deleted ticket keeps its key and old title, struck through. A renamed ticket's pill shows its new title.
- Only keys of real tickets become pills. A made-up key, text inside code, or part of a longer word (`UTF-8`, `v2-REM-5`) stays as typed.

<AppScreenshot name="ticket-pills" caption="Ticket keys in Rem's reply become pills with each ticket's status mark and title. The task card below lists the ticket it works on." />

### Work Rem starts on its own

[Self-work](./board.md#self-work) shows in the chat like work you asked for: a task card when it starts and an update when it finishes.

- Each card is its own message, so you can reply to one piece of work alone. *Changed in 0.7.0.* Up to 0.6.2, cards started together share one message with a line such as "Started 3 things while you were away: 2 tickets and 1 research run."
- A ticket's start notice names the ticket's project, such as "Started REM-12 (project: Raticode) from my To do while you were away." *New in 0.7.0.*
- When the work finishes, its update is a [reply](#replies) to that start notice.
- Ranking and research updates name the tickets they proposed, left out or closed.
- Under Rem's name, the side pane has a **Start self-work** button, which reads **Stop self-work** while it's on. It starts self-work now, without waiting for quiet minutes, and runs it toward the current objectives until you stop it; see [Start or stop from Rem's side pane](./board.md#start-or-stop-from-rem-s-side-pane). New in 0.6.1.
- With [several Rems](./rems.md#one-rem-at-a-time), the side pane starts with every Rem's picture and name. Pick one to see only its self-work button, objectives and tasks; pick none to see every Rem's, each objective and task with its Rem's name tag. It's the same choice as the pictures at the top of the chat. *New in 0.7.0.*
- The gear at the top right of the chat, beside search and the **⋯** menu, opens the picked Rem's [settings](./rems.md#each-rem-s-settings) (its self-work, projects, max threads, limits and allowance use) in the side pane in place of the threads, with a back arrow to the threads. *New in 0.7.0.*
- The side pane lists self-work's [Objectives](./board.md#objectives) above the tasks, newest first with open ones on top and [stale ones](./board.md#order-sessions-and-stale-objectives) from earlier sessions folded below, and a task that serves one shows it under its name.
- The **While you were away** card sums up what self-work did since you last looked. When workflows ran in that time, it adds a line such as "6 workflow runs: 5 passed, 1 failed · est. $0.42". Select it to open [Workflow runs](../studio/runs.md#every-workflow-s-runs) from that moment (from 0.5.5). When triggers are on but [not starting](../studio/runs.md#triggers-that-aren-t-starting), it adds a line such as "2 triggers aren't starting" that opens Workflow runs, where each is listed with why. *New in Raticode 0.8.0.*
- When self-work stops, after a [timed window](./board.md#timed-self-work), when [its stop condition is met](./board.md#stop-condition-and-latest-time) or when you turn it off, Rem posts [a report](./board.md#the-report-when-self-work-stops) listing each task it worked on and how it went. Select one to open it.

### Project folders and files

Rem can open or create a local project folder when your request needs one. It never opens a project in places that hold sign-ins or system state. It sends you a file from one of those places only when your own message names that exact file.

Those places, on Linux, macOS and Windows:

- SSH, GPG and cloud tool folders, and coding agents' sign-ins
- Browser profiles: Chrome, Chromium, Edge, Brave, Vivaldi, Opera and Firefox
- macOS keychains and cookies; Windows saved credentials and protected keys
- Raticode's own data

Files whose names usually hold secrets, such as `.env`, keys and certificates (`.key`, `.pem`, `.p12`), follow the same rule wherever they are. A request from a paired phone never gets keys, certificates or password stores, even when it names the exact file, and a phone that asks for them is locked until you unlock it on the computer. See [Suspicious requests lock the phone](../mobile/pairing.md#suspicious-requests-lock-the-phone).

A task can work in an open project or in any folder inside one. *New in Raticode 0.8.1.*

- **A subfolder keeps its task.** The project list shows a Git repository's main folder, not its subfolders. A task Rem set up in a subfolder used to stop, and refuse follow-ups, once the list no longer named that subfolder.
- **A changed Project counts for stopped work.** After you change **Project** in the task sheet, a stopped or paused task continues in the new folder, in a new thread, when you follow up or resume it.
- **A refusal names the folder.** When a task can't use its project folder, Rem says which folder it is and why. It may be closed in Raticode, deleted, a link to somewhere else, or inside a repository's `.git` folder, where no task may work.

### Earlier messages

Rem's chat opens with its newest 200 messages (from 0.5.5). However long the conversation gets, opening and refreshing it costs the same.

- **Show earlier messages**, at the top of the chat, adds the 40 messages before them. Scrolling up to the top does the same.
- What you were reading stays in place while earlier messages are added above it.
- Messages you loaded stay while new ones arrive. The **new messages** button counts only messages that arrive while you read further up.
- Clicking the **new messages** button jumps straight to the end of the chat, however far up you are and however many earlier messages you loaded; it keeps the end in view while the messages it passed finish laying out. *Changed in 0.7.0.* Up to 0.6.2, from far up it could stop short of the end.
- A reply's group brings its first message and its other replies along, even when they're older than the messages loaded.
- A task's **Conversation** updates list the messages loaded in the chat.
- The phone app pages back through Rem's chat the same way.

### Search the conversation

Click the magnifying glass in the chat header, or press Ctrl+F (Cmd+F on a Mac) in Rem's chat. Search covers the whole conversation, back to its first message.

- It looks in your messages, Rem's replies and their **Details**, task updates, task card titles and attached file names.
- It ignores case, and every word you type must appear in the message. The desktop matches words itself; no model reads them.
- Results come newest first, with the time and a highlighted snippet. A match found only in a task title or file name says so. **Show more results** loads the next 50.
- Click a result, or press Enter for the newest, to jump there. A result older than the loaded messages loads everything back to it first. The message unfolds and the matching words flash.
- Search keeps your Rem filter unless it hides the result you open. In that case, the chat shows everyone and highlights the message. If you had Astra selected, choose **Back to Astra** to restore the filter. Your draft stays in the message box. *Changed in Raticode 0.8.0.*
- **Done** or Escape closes search without moving the chat. Your scroll position and unsent message, with its attachments, stay as they were.

## Tasks

The sidebar groups Rem's tasks. Click a task to open its details; Rem's chat, when it shows, also jumps straight to the message that started the task's newest run, opening the replies it's in and loading earlier messages first when it's further back. Another plugin showing in the main area stays. **Edit** in a task's **⋯** menu only opens it. *New in 0.7.0.*

| Group | Holds |
| --- | --- |
| **Working on** | Running tasks (spinner and phase) and queued ones (clock) |
| **Needs you** | Runs that failed, need your answer or ended unclear, and tasks on hold. It reads **Updates** when none of them needs an answer from you. |
| **Coming up** | Scheduled tasks, tasks waiting for others, and tasks with no schedule |
| **Paused** | Paused runs (**Paused**, or **Paused for your work**) and tasks whose schedule you paused (**Schedule paused**) |
| **Done** | Tasks that finished within the last 7 days, newest first. Starts folded, and shows 50 at a time with **Show more**. |
| **Archived tasks** | Every older finished task, and every finished task you archived, newest first. Starts folded. See [Archive finished tasks](#archive-finished-tasks). *New in Raticode 0.8.0.* |

### Updates while a task runs

*New in Raticode 0.8.1.* In **Settings > Rem > Chat and threads**, choose **When should Rem update you on a running task?** The choice applies to all Rems on this computer, including work already underway.

| Choice | What arrives in Rem's chat |
| --- | --- |
| **When something important happens** (default) | A short @You message when a worker reports a milestone, at most once every five minutes per run. |
| **Once per hour** | The latest milestone or the current stage after an hour of work, then once an hour. Switching away discards any unsent milestone. |
| **Only when stuck** | A question when the worker needs your help. |
| **never** | No @You updates or questions during a turn. You still get results and requests that need a decision when work stops. |

Each @You message goes in the task's own [conversation thread](#replies): the replies of the message you asked in, or of the card that started work you didn't ask for in chat. It stays there after a restart, and when a later message of yours continues the task. The thread moves to the end of the chat and shows as unread, and your answer goes in it too. While a question is still open, it also shows under the conversation's first message when the replies are folded, so you don't miss it. The first time Raticode opens after this update, it moves @You messages already in the chat, and your answers to them, into their tasks' threads.

With the first three choices, questions come through right away. The worker can keep working on other steps while you answer. For a ticket, the Rem that owns it uses its own [Auto mode](#auto-mode-decides-for-you) setting. With Auto mode on, it handles routine decisions and can still ask for help signing in.

Choose **Answer task** or reply directly to the question on your paired phone. Send text only. Never paste passwords or tokens into chat.

On the desktop, your answer has its own draft. Send or cancel it to return to the message you were writing. After a reload or restart, the original draft returns as plain text. Choose **Answer task** again on the same open question in the same conversation to resume an unfinished answer.

If you choose **Take back** while answering, the unread message goes into your ordinary draft. If Rem has already read it, the message returns to chat. Your answer reopens with the original question unless you continued editing the ordinary draft.

Raticode handles each **Take back** separately. If Rem refuses one, Raticode removes the files it added and restores the previous reply target unless you chose another one. It keeps text you edited. For example, if you take back two messages, edit the newer one and Rem refuses both, your edit stays in the draft and the untouched older message leaves it.

Your answer goes to that worker and can restart its provider in the same turn. If the worker finishes just after asking, Rem keeps the turn open for up to two minutes from the question, or five minutes for a proposed command. Once the turn ends, send a follow-up in the task's thread.

#### Run a proposed command

If the worker needs help signing in or reading a file, it can propose a command. On the desktop, choose **Review command…** and read the entire command. **Run** starts it once as you, in your home folder, outside the worker's sandbox. It can change your files. Choose **Cancel** if you don't recognize the program or its arguments. A chat reply can't run it. *New in Raticode 0.8.1.* The window also names the exact program file it will start, such as `/usr/bin/gh`. For a program given by name, such as `gh`, Raticode searches your `PATH` but skips folders in a Git checkout, a `node_modules` folder or a Python environment, where the worker could have put one with the same name. Folders of nvm, pyenv, asdf, Homebrew and similar tools count as your own even though the tools are Git checkouts. If Raticode finds the program nowhere else, run the command yourself in a terminal. A command that gives the program's full path starts that file, wherever it is. If the program, or a file the command names, changes while the window is open, **Run** starts nothing and says which file changed. That covers full paths and paths from your home folder, where the command runs. The window doesn't show what's inside a script. It also doesn't check files the script loads, or ones a program finds in another folder you give it, as with `make -C`, so read a script the worker could have written before you run it.

Raticode starts the program directly. It accepts up to 180 plain ASCII characters with single spaces between arguments. Use absolute file paths without spaces. Shell syntax, quotes, tabs, line breaks and hidden characters are refused. Stop RT Computer Use before running a command. Complete any sign-in in the terminal that opens. Only the exit status goes back to the task. If the question closes first, follow up in the thread.

This applies to local worker turns, including repairs. Reminders, conversation tasks and tasks handed to another computer don't offer these messages.

### What needs you, outside the side pane

How many things need you also shows when Rem's side pane is closed. It counts the runs under **Needs you** that wait for your answer and the tasks on hold, not the updates you can dismiss. *New in 0.7.0.*

- **Rem's button in the sidebar** gets a small number badge, up to **9+**. Screen readers hear it as "2 things need you", and hovering the button says the same.
- **The app icon** shows the same count: the dock badge on macOS, and on Windows a dot on Raticode's taskbar button whose description says how many things need you. On Linux the count shows only on docks and launchers that support the LauncherEntry badge, such as KDE Plasma's task manager and the Ubuntu dock; others show nothing.
- **The tray icon** says it too. Hovering it reads **Raticode · 2 things need you**, or **Raticode · running in background** when nothing does; while you dictate to Rem it reads **Raticode · listening for Rem**.
- The badges change only when the count does, and go away when nothing needs you.
- To keep the app icon plain, turn off **Show what needs you on the app icon** in [Settings › General](../reference/settings.md#categories). Rem's sidebar badge and the tray stay. Turning off the Rem plugin clears the app icon and the tray's count too.

The tray icon's menu works with the window closed. Right-click the icon on Windows; on macOS and most Linux desktops, click it. *New in 0.7.0.*

| Item | What it does |
| --- | --- |
| **2 things need you** | The count, greyed out. It reads **Nothing needs you** at 0. |
| **Open what needs you** | Shows the window with Rem's home, and Rem's side pane on its **Needs you** group, open and focused. A task you had open in the side pane goes back to the list. |
| **Pause all triggers** | Pauses or resumes every workflow trigger on this computer; checked while they're paused. See [Pause all triggers](../workflows/triggers.md#pause-all-triggers). |
| **Open Raticode** | Shows the window as you left it. On Windows, clicking the tray icon does the same. |
| **Quit Raticode and stop background work** | Quits Raticode. |

Each task's menu has **Edit**, **Pause** or **Resume** for a run, **Run now** (or **Run again**, or **Stop current run**), **Pause schedule** or **Resume schedule**, **Make it a workflow** for a repeating task that has passed twice, **Dismiss** for runs that need you, **Archive** for a task in **Done**, **Move back to Done** for a task you archived, and **Delete**.

- **Pause** pauses the run that is going. See [Pause and resume a task](#pause-and-resume-a-task).
- **Pause schedule** stops future runs of a repeating task. A run already going carries on.
- **Stop** cancels the current run. A stop that can't be confirmed shows as an unknown outcome and isn't retried automatically.
- **Delete** removes the task but keeps its history.

### Dismiss all updates

**Dismiss all** in the **Needs you** (or **Updates**) group heading clears every task update in one click. Its count says how many it clears.

- **What it dismisses:** runs that failed, couldn't finish or ended unclear, the same as pressing **Dismiss** on each one.
- **What stays:** a run that asks you a question, and a task **On hold** because a task it waits for didn't succeed. They stay under **Needs you** until you answer, retry or start them. With only those left, the button is gone.
- **Nothing else changes:** no task or run is stopped, edited or deleted, and a repeating task keeps its schedule. As after a single **Dismiss**, a dismissed one-time task leaves the list. Its card stays in the chat, and Raticode removes the task and its work thread 30 days after its run finished.
- Only the updates on screen when you click are dismissed. One that arrives a moment later stays.
- **It doesn't make you wait.** The updates leave the list as soon as you click, and Raticode saves the dismissal in the background, so you can go straight on to the next thing. **Dismiss** on a single update works the same way. If the dismissal can't be saved, the updates come back and the side pane says why. New in 0.6.2.
- The phone has the same button, and the CLI has `Raticode rem runs acknowledge-all`.

### Archive finished tasks

**Done** lists only the tasks that finished in the last 7 days, newest first, so the work you were waiting on is near the top. A finished task moves to **Archived tasks** by itself a week after its run ended. *Changed in Raticode 0.8.0.*

- **Archive all** in the **Done** heading moves every task **Done** shows to **Archived tasks** in one click. **Archive** in a task's menu moves just that one.
- **Nothing is deleted.** Archiving only marks the task. Its runs, threads, results and chat cards stay, and a chat card still opens the task.
- **Undo** appears beside **Archived tasks** for two minutes after **Archive all** and moves those tasks back. **Move back to Done** in an archived task's menu does the same for one task that finished within the last week; an older one stays archived.
- **A task you run again** leaves **Archived tasks** while it runs, and its finished run puts it back in **Done**.
- **Archived tasks** shows only its count until you open it. It then loads 50 tasks at a time, with **Show more** for the next ones, so the list stays quick with thousands of finished tasks.
- One-time tasks are still removed 30 days after their run finished, archived or not, as [Dismiss all](#dismiss-all-updates) describes.
- The phone leaves archived tasks out, and the CLI has `Raticode rem tasks archive`, `rem tasks unarchive` and `rem tasks list --archived`. See [Tasks and runs](../reference/cli-rem.md#tasks-and-runs).

### Pause and resume a task

Any running or waiting task can be paused, whether you asked for it or self-work started it. Use its menu or task sheet, the phone, `Raticode rem runs pause`, or ask Rem ("pause that task", "resume the audit").

| | Pausing a run | Pausing a schedule |
| --- | --- | --- |
| **What stops** | The run going now | Future runs of a repeating task |
| **What it keeps** | The same run, its thread, the provider's session and any worktree | The task |
| **Its thread slot** | Freed while paused | Not affected |
| **Undo** | **Resume** | **Resume schedule** |

**How pausing works.** Raticode stops the worker's current turn right away, the same way **Stop** does, but keeps the run instead of ending it. No provider can freeze a turn halfway, so this is stop-and-resume for every provider:

- Work finished before the pause stays: edits, commits and saved reports.
- A command running at that moment is cut off, not continued.
- **Resume** sends a new turn into the same thread. The worker is told it was paused and checks what it already did before carrying on.
- The provider continues its saved session when it has one, and otherwise reads the thread so far.
- A run paused while its work was being reviewed resumes with a fresh review of the saved work. A run paused before it started simply starts.

**While a run is paused:**

- It shows **Paused** in the task list, on its chat card and on the phone, at the step it reached.
- It isn't finished and doesn't need you, so it never shows as **Done** or **Needs you**. Its board ticket moves to **Blocked** with a "Paused" comment saying why.
- A task that [waits for it](#start-a-task-after-another) keeps waiting.
- Scheduled times for a repeating task pass without starting a second run.
- Restarting Raticode keeps it paused. A pause asked for just before a restart settles as paused, not stopped.

**Resuming** continues the same run, never a fresh copy. **Run again** and a follow-up message in its thread also resume it. **Stop** ends a paused run.

**Quitting or restarting Raticode** stops the turn a task is running but doesn't end the run. That includes the backend restart a change in **Settings > Developer > Feature Preview** causes. When the backend starts again, Rem checks the run's saved thread and continues it in the same thread and worktree, without you asking. A **Stop** or **Pause** you asked for just before the restart still applies.

### Make it a workflow

*New in Raticode 0.6.0.*

A repeating task pays for a full agent run and a separate review every time. When it does the same thing each run, a [workflow](../workflows/rattish.md) can do it for less. After a **Daily**, **Weekly** or **Custom** cron task has passed twice, its menu offers **Make it a workflow**.

1. **Rem drafts it.** A normal Rem task starts in the same project. Its worker uses the workflow-builder skill to draft a `workflow.rattish` from the task's instructions and the commands and files its successful runs used. Steps that ran the same way each time become command or script steps. Agent steps stay only where a step needs judgment.
2. **The draft is checked.** It must pass `rattish check` and `rattish preflight`, and its [test set](../workflows/tests.md) gets one test case, which runs once. The task's review checks all of that like any other task.
3. **The finished card compares costs.** It shows the task's average cost per run, from the [usage ledger](./usage.md), next to the workflow's test-run cost. A cost a provider didn't report shows as unknown, never as $0.
4. **You decide.** **Switch over…** shows the workflow's files, the cron trigger it will add (the task's schedule and time zone) and **Approve and switch over**. That adds the trigger, approves exactly the version you saw through [Approved versions](../workflows/triggers.md#approved-versions), and runs **Pause schedule** on the task.

- Nothing switches without you. Rem's chat has no way to switch over, agent tokens can't reach it, and `Raticode rem tasks switch-over` refuses to run inside an agent turn.
- **Resume schedule** on the task undoes it: the task runs on its schedule again and the workflow's trigger turns off. Switching over again turns the same trigger back on.
- If the task needs open-ended judgment every run, such as research that picks new sources each time, Rem says switching won't save much and stops without a draft.
- While a draft exists, the menu doesn't offer another. Delete the drafting task to start over.
- If the workflow changed after you opened **Switch over…**, nothing switches and the new version loads for review.

From the CLI: `Raticode rem tasks make-workflow TASK_ID` and `Raticode rem tasks switch-over TASK_ID --yes` (see [Rem from the CLI](../reference/cli-rem.md)).

### Add or edit a task

Choose **+**, or just ask Rem in the chat. The task sheet has:

| Field | What it sets |
| --- | --- |
| **What should Rem do?** | The worker's instructions |
| **Kind of work** | **Research**, **Maintain** or **Develop**. Rem also creates **Errand** and **Reminder** tasks, shown read-only. |
| **Project** | The folder the work happens in. Develop tasks for standalone tools can run without one. |
| **Rem** | When editing, once you have [added a Rem](./rems.md): the Rem that owns the task and runs it from its next run. See [Which Rem owns a task](./rems.md#which-rem-owns-a-task). *New in Raticode 0.8.0.* |
| **When** | **Once**, **Daily**, **Weekly**, **Repeat** (new in Raticode 0.8.0) or a **Custom** cron schedule. Custom uses crontab weekdays (0 and 7 are Sunday, so `0 9 * * 1-5` is 9:00 Monday to Friday) and saves them as day names, such as `0 9 * * mon-fri`. Use a day of the month or a weekday, not both. Under the field, Rem shows the schedule in words, such as **Every Monday at 9:00**, and its next three times, or why the expression isn't valid, before you save. An uncommon expression shows by itself. |
| **Start after** | One-time tasks only: tasks this one waits for. See [below](#start-a-task-after-another). Rem can also set [other start conditions](#start-at-a-time-or-after-what-is-running). |
| **Done when** | The checks the reviewer uses. Leave this empty and Rem proposes checks, tagged **Suggested**. |

Under **When**, choose **Repeat** to run a task at a fixed interval. Choose **Minutes** and enter a whole number from 1 to 525,600, or choose **Hours** and enter 1 to 8,760. If you save a new task at noon with a 90-minute repeat, its first run is due at 1:30 PM. When you reopen the task, the field still shows 90 minutes. Rem shows exact multiples of 60 minutes in hours.

Edits apply when you save. If you change the instructions for a running task, choose **Save and update** to update the running thread.

**On desktop (changed in Raticode 0.8.0)**, starting, queuing or saving a task includes the last line you typed in **Add a check**. Press **Enter** or choose **+** to add another line. Blank lines don't count. A task can have up to 40 checks of up to 4,000 characters each. If saving fails, your text stays in the form.

The task sheet saves only the fields you change. If you rename a task while someone else changes its instructions or picks a different Rem, the sheet shows those changes and keeps the name you typed.

If you both edit the same field, the sheet keeps your draft and shows the saved version above the save button. Choose **Keep mine** to keep your edit or **Use saved** to take the saved version for that field. Resolve each conflict before saving. **Discard** drops all your unsaved edits.

### Start a task after another

A one-time task can wait for other tasks and start by itself once all of them succeed. Ask in your own words ("after the audit finishes, start four threads to fix what it finds"), or pick tasks under **Start after**. The button then reads **Queue task**.

<AppScreenshot name="rem-task-waiting" caption="A task waiting for another one. Its sheet shows the task it waits for and where that task stands, with Start now to skip the wait." />

**While it waits**, the task sits under **Coming up** with an hourglass and a line such as "Waiting for “Audit the CLI” to finish". Its sheet lists each task it waits for and where that task stands. Tap a title to open it.

*New in Raticode 0.8.1.* When Rem queues a task behind another one, a clock appears beside the task in the conversation, even if Rem's reply doesn't mention the wait. Click the task to see what it's waiting for. Its status changes when it starts or goes on hold.

**When they all succeed**, Rem starts it the usual way and posts a chat card. It still waits for a free worker under [Capacity](#capacity), works only in its own project and gets the same review. Its worker is told what the earlier tasks found, with their summaries and saved reports.

A task it waits for being paused only delays it.

**If one fails**, or is stopped, blocked, deleted, has its schedule paused or will never run, the waiting task moves to **Needs you** as **On hold** with the reason. Rem says so once in the chat. Then:

- **Retry “…”** runs that task again, and the waiting task goes back to waiting.
- **Start now** starts the waiting task straight away.
- **Delete** drops it.

**When the next step depends on the results**, Rem doesn't guess the split up front. It holds your request and answers it once the first task succeeds, using its results. The request shows as **Queued until “…” finished**, with Rem's answer below.

Rules:

- A task can't wait for itself, and tasks can't wait for each other in a loop.
- Repeating tasks can't wait. A one-time task can wait for a repeating one: it waits for that task's next run, or counts its last success when no run is coming.
- Before a task starts you can change or clear what it waits for. Clearing it starts the task. A task that already started keeps what it waited for.
- Waiting is saved with the task. Closing or restarting Raticode never starts a task twice or loses one that was waiting.

### Start at a time, or after what is running

Tell Rem when a one-time task should start:

| You say | It waits until |
| --- | --- |
| "at 7 AM" | That time, in the computer's time zone unless you name one |
| "after the audit finishes" | The named tasks succeed. One failing puts it [on hold](#start-a-task-after-another). |
| "after everything running is done" | Every Rem task queued or running when you asked has ended, however it ended: done, failed, blocked or stopped. Work started later, and tasks already paused when you asked, don't count. A listed task that's paused later keeps it waiting until it's resumed and ends. |
| "whenever nothing is running" | No other Rem task is queued or running. This is checked live, and while the task is ready, self-work starts nothing new so it gets its turn. |
| "after the self-work window ends" | The running [self-work window](./board.md#timed-self-work), or the next one, ends |

- **Combined**, every condition must be met, so "at 7 AM, after everything running is done" starts at whichever comes later.
- **While it waits**, the task shows under **Coming up** with a line such as "Waiting for 2 running tasks to finish and until 7:00 AM Fri (Asia/Irkutsk)". Its sheet lists each condition. Tasks open when you select them; times and windows are plain lines.
- **Start now** starts it straight away and drops every condition.
- It starts once, and the conditions are saved with it, so a restart doesn't lose or repeat it.

## How work is checked

Each run of a work task goes through **Plan**, **Work**, **Check** and **Report**.

1. **Work.** A worker thread does the work with the task's provider and the project's permissions. Rem answers the worker's routine questions. It asks you only for a missing fact or something only you can authorize, such as publishing, deploying, spending money or deleting something permanently.
2. **Check.** A separate, read-only **review** checks every acceptance criterion against files, command results and saved reports. Evidence it can't confirm doesn't pass. The worker's receipts it reads are the worker's tool calls and their results; the worker's progress notes and thinking are left out, so the reviewer reads what was done, not the worker's account of it. Research must save a report. When Raticode ran the project's decided check itself, the reviewer sees that result next to the worker's receipts and trusts it over them (see [Raticode runs the project's check itself](#raticode-runs-the-project-s-check-itself)). Develop and maintain work that changes code names the test that proves it (see [Code changes name their proving test](#code-changes-name-their-proving-test)), and phone tests run on Raticode's own emulator (see [Phone tests run on Raticode's own emulator](#phone-tests-run-on-raticode-s-own-emulator)). With the screenshot review turned on, work that changes what a user sees is checked from screenshots the reviewer takes and opens itself (see [UI changes are checked from screenshots](#ui-changes-are-checked-from-screenshots)). The review also lists findings, each a blocker, should-fix or note, and for work that changes files it checks the change against the project's standards file (see [Findings and the project's standards](#findings-and-the-project-s-standards)). A Claude Code review runs its commands in [Claude Code's sandbox](./board.md#claude-code-s-sandbox).
3. **Repair.** If the review fails, or finds a blocker, the work goes back to the worker, up to two times. After that the task moves to **Needs you** with the reason. Notes never send work back and don't count toward the two. After the first review, only a finding the repair left unfixed, a regression, a problem the repair introduced (including any security problem in the task's code), a failed check or a failed criterion sends the work back again; a new finding becomes a follow-up note (see [Later reviews only send back what's left](#later-reviews-only-send-back-what-s-left)).

Task cards show how many checks passed, failed or haven't run.

When the reviewer's answer can't be read, for example because it ended in prose instead of its verdict or skipped a check, Rem doesn't pay for a second review straight away. It sends the same review session one short message with what was wrong and the verdict's shape, and asks for only the verdict. The task shows **Asking the reviewer to restate its verdict** meanwhile. If that answer can't be read either, or the provider couldn't continue the session, Rem reviews the work once more in a fresh session, and only reports a problem when that answer can't be read. Each restate is kept on the run. New in 0.6.0.

A task shows **Plan** only until its work starts. A [sleeping](#sleeping-tasks) task stays at **Work**. A run stays at **Check** when it waits to be checked again: you retried the review, the review hit a temporary provider problem, Raticode restarted mid-review, or the proof depends on a later event.

A finished run keeps its result on every card, on the computer and the phone, even after its task is deleted.

### Seeing which checks failed

When a run needs you, or is being fixed after review, open the task. Under the run's summary the sheet lists:

| List | Shows |
| --- | --- |
| **Failed** | Each failed check by name, with the reviewer's reason |
| **Unresolved** | Checks the review couldn't confirm, and why. A pass with no backing, such as no recorded test run, lands here. |
| **Not checked** | Checks the review didn't reach |
| **Passed** | Folded away; click to see each check and its evidence |
| **Notes** | Folded away. The review's notes, and any should-fix finding after its one return, each with its axis and file. They never block the run. |

<AppScreenshot name="rem-task-checks" caption="A run that couldn't finish. The task lists each check by outcome, with the reviewer's reason for every failed or unresolved one. This group reads Updates because nothing here needs an answer from you." />

Long reasons show three lines; **Show more** opens the rest. Before a review runs, the sheet only counts the checks that haven't run. The phone's task screen shows the same lists, **Notes** included (it needs an up-to-date computer).

**Retry review** re-checks saved work without redoing it, for when a review was interrupted, such as by a provider error or a restart. The run keeps the repairs it already used. A run that blocked because the review still found problems after its two repairs isn't interrupted: it shows no **Retry review**, and the update lists what the review found. Fix that, or use **Run again** for a fresh start. A worker thread keeps one transcript across runs of the same task, with its steps folded under **Show thoughts**.

### Two tasks in one project

When a task starts while another is already changing the same Git project, Rem gives it a temporary worktree on a `rem/` branch and removes the worktree afterwards, keeping the branch. If the project has an approved [setup file](../studio/worktree-setup.md), it runs in that worktree before the worker starts, and the task's status shows the result. A project with a worktree skill and a decided landing branch gets [a worktree for every task](#changes-land-on-the-project-s-branch) instead.

### Changes land on the project's branch

In 0.5.5 and earlier the branch is always `dev`. From 0.6.0 it is a per-project decision.

This applies when a project has a worktree skill on in **Rem resources** (**Settings > Rem > Chat and threads**), such as `worktree-dev-flow`, and a decided **landing branch** (topic `branch.integration` in [Rem's decisions](#rem-s-decisions)). Raticode has no built-in branch: a project scan finds it (see [How Rem finds the answers](#how-rem-finds-the-answers)) and you confirm it, or Rem takes the scan's answer for now in auto mode. A branch a worker suggests always waits for you. You can also set it, or a default branch for every project, in [the landing settings](#turn-landing-off-or-land-somewhere-else).

**Raticode makes the worktree and lands the work.** *New in 0.7.0.* For a develop or maintain task:

1. Before the worker's first turn, Raticode makes the task's **worktree** under `.worktrees/<slug>` in the repository, on a branch of the same name, from the tip of the local landing branch. It never starts from your checkout's own branch, which may be the one your app runs from. If the project has an approved [setup file](../studio/worktree-setup.md), it runs there first; without one, Raticode links the packages the project folder already has installed, found from its lockfiles (new in 0.7.0). Either way, installed packages are already linked.
2. The worker makes and commits its change on that branch. It doesn't make a worktree, link packages or land anything.
3. Nothing reaches the landing branch until the review accepts the work and no finding sends it back. A **Blocker**, or a **Should fix** on its one return, keeps the work off the landing branch until the repair passes its own review. *Before Raticode 0.8.1, work whose checks all passed landed first, and its blocker went to the worker afterwards.* New files the worker never added to Git send it back too, with their names, because a commit doesn't hold them. A stop, a pause or a follow-up that comes while the work waits behind another task's landing keeps it off the branch. *Both new in Raticode 0.8.1.* Then Raticode moves the branch onto the newest local landing branch (a rebase), runs [the project's check](#raticode-runs-the-project-s-check-itself) again if that changed the commit, and fast-forwards the landing branch to it. If the landing branch is checked out in a folder, Raticode fast-forwards it there. It never makes a merge commit and pushes nothing.

**Only the commit the review accepted lands.** Raticode notes the branch's newest commit, read from the repository it recorded, when the review starts. If the branch has a newer commit before the check runs again or before it lands, Raticode doesn't check or land anything: the work goes back to a fresh review, which sees the newer commit. This uses the same limits as a review whose files change: two fresh reviews at once, then waits of 1, 5 and 15 minutes, then the task stops. Raticode's own rebase onto the landing branch and its removal of Co-authored-by lines happen after this comparison, so they don't send the work back. *New in Raticode 0.8.0.*

When it can't land cleanly, the task goes back to the worker:

- **A conflict**: the message names the conflicting files. The worker resolves them in the worktree, and Raticode lands the branch after the next review.
- **The check fails** after the rebase: the worker gets the check's output.
- **The landing branch keeps moving**: after three tries, the worker brings its branch up to date and the next review lands it.
- **Work on another branch**: commits the worker made on a branch of its own, outside its worktree, go back to it to move onto the task's branch.
- **Uncommitted changes** in the worktree: the worker commits or undoes them.

If the folder where the landing branch is checked out has uncommitted changes, Raticode can't fast-forward it there, and the task moves to **Needs you** naming that folder.

**Once the work lands, its worktree and branch go.** *New in 0.7.0.* When the task succeeds, Raticode removes the worktree with `git worktree remove`, never forced, and deletes the branch. No model is asked. It checks first, and keeps both when:

- the landing branch doesn't contain every commit of the branch
- the worktree has uncommitted changes or untracked files
- another task's run, going or paused, works in that folder, or a sandboxed turn or program does, such as a terminal or a dev server (programs are seen on Linux only)
- the branch is checked out somewhere else, such as your project folder, or git refuses, for example for a locked worktree

The reason is kept with the task's run and in Raticode's log. A worktree kept only because something was using it is tried again every hour for a week. Ignored files such as builds and a linked `node_modules` go with the folder; a link's target is left alone. Empty read-only files a stopped sandboxed command left there are removed first. A cleanup that fails never undoes the landing, and nothing is pushed. The ticket's **Changes** section still shows the patch that landed.

One the task never used is removed when the task ends. A later run of the same task whose branch hasn't landed continues in the same worktree, and so does a board ticket started again, by Rem or by you: each start is a new task, but the ticket keeps one worktree and branch, and the worker is told to build on the commits already there. Before the worker's first turn, Raticode moves that branch onto the newest landing branch when it can without a conflict, so the check sees what landed since (such as a [setup file](../studio/worktree-setup.md)). It moves the branch only while the worktree is still on it: a worker that switched the worktree to another branch, such as `main`, leaves it where it is rather than having Raticode rebase that branch outside the sandbox. Raticode then runs the project's approved setup there if it never finished in that worktree. Once that branch lands or its worktree is gone, the next start begins from the landing branch. *New in 0.7.0.*

**When Raticode can't make the worktree**, for example because git fails, the worker follows the skill instead:

1. makes its change on its own branch
2. rebases onto the local landing branch, reruns its checks and fast-forwards that branch, without asking, in whichever folder has it checked out with no uncommitted changes
3. pushes nothing

Before accepting, Rem checks the worker's branches. One with commits not on the landing branch, or uncommitted changes, goes back to the worker. If repairs don't land it, the task moves to **Needs you** naming the branch.

The landing branch must also contain the commit [Raticode's own check](#raticode-runs-the-project-s-check-itself) ran on. If it doesn't, the work that landed isn't the work that was checked, so the task goes back to the worker naming both commits. *New in 0.6.1.*

- The branch is fixed when the task starts, so changing the decision doesn't move a running task's goal.
- Branches other tasks are working on at the same time don't count.
- Only a git command that writes a branch makes it the task's: a commit, merge, rebase, reset, cherry-pick or `git branch`, `checkout -b`, `worktree add -b` and the like, in that branch's folder or naming it. Reading one never does, even next to a write on the same line: `git log`, `merge-base`, `merge-tree`, `rev-parse` or `git branch --contains` leave a branch alone, and a word such as "reset" inside a branch name is part of the name. In Raticode 0.7.1 a task that compared its work with another task's branch, or named a branch like `dev-backup-before-reset`, was sent back to put that branch's commits on its own and then blocked. A commit after `cd` counts for that folder's branch also when the command runs inside `bash -lc '…'`, as Codex runs commands, or calls git by its path, such as `/usr/bin/git`. A branch an earlier round found as the task's is read again each round: it stays only while the commands that wrote it still read as writing it, and one saved before Raticode kept those commands is let go when it is another task's own worktree branch. So a task blocked for another task's branch can land when you ask Rem to continue it. *Fixed in Raticode 0.7.2.*
- A branch that only points at a commit some branch already had when the task started, such as a backup of `dev` made before resetting it, holds no work of the task's and doesn't count. One the task committed to does. *New in Raticode 0.7.2.*
- A request to keep the work off the branch ("don't merge it into dev", "don't land it on the integration branch") skips the check, and Raticode makes no worktree for it.
- A project without a decided landing branch has no landing check, unless the [default landing branch](#turn-landing-off-or-land-somewhere-else) exists in its repository. Its first develop or maintain task scans for one, and the answer waits for you (or is Rem's provisional one in auto mode).
- **Projects that already landed on `dev` keep doing so.** When you update, every project where Rem already checked tasks against `dev` gets a confirmed `branch.integration` decision of `dev`, marked **carried over**, so nothing changes for them. This happens once: if you later forget that decision, it isn't brought back.

### Turn landing off, or land somewhere else

*New in 0.7.0.*

**Settings > Rem > Commits and landing > Landing** shows where finished work lands and whether Raticode lands it by itself:

- **Land finished work automatically**: on by default. Turn it off and Raticode still makes each task's worktree from the landing branch, but nothing lands after the review: the work stays on the task's branch and worktree, the ticket's **Changes** section shows its patch, and you land it with **Accept** or by hand. The worker is told not to land it, even where the task or the worktree skill says to.
- **Default landing branch**: the branch for a project with no landing branch decision, used only when the project's repository has it. Empty means none, as before. Any name is accepted here, and the field suggests the branches every listed project has. A project whose repository lacks it shows "release isn't in this repository, so nothing lands here" (with your branch's name) instead of a branch, and Rem doesn't tell you its work lands there.
- **Each open project** has its own **Landing branch** and **Lands automatically** (**Use the default**, **On** or **Off**). The project's branch is its `branch.integration` decision: changing it here records a new decision as yours, which the Decisions list shows, and editing that decision changes it here.
- **A project's branch must exist in its repository.** Its **Landing branch** field suggests the repository's local branches as you type. A name the repository doesn't have is refused with the reason, such as "devv isn't a branch in Raticode. Its branches include dev, main and test.", and no decision is recorded. The same goes when you ask Rem in chat or use `Raticode rem landing set --project`. A decided branch deleted later shows "devv isn't in this repository, so nothing lands here. Choose one of its branches." *New in 0.7.0.*

A setting applies to tasks that start after the change; a running task keeps the branch and choice it started with.

**One task can land elsewhere.** Tell Rem where ("land this on release") and that task's work lands on `release` instead, even with landing turned off, since you asked. Only a develop or maintain task in a project can name a branch this way, since only their work lands. When Raticode can't use the branch you named, the task stops before any work, marked blocked, and Rem's update says why so you can fix it and start the task again:

- **The branch doesn't exist** in the repository. Create it or name another.
- **The project has no worktree skill on** in **Rem resources** (**Settings > Rem > Chat and threads**), so Raticode lands nothing there. Turn one on, or tell Rem to leave the work where it is.
- **The request also says not to land it there**, such as "land this on release" with "don't merge it into release". Tell Rem which you meant.
- **It's a release branch**: `main`, `master`, `stage` or `test`, unless it's already the project's landing branch. Release work stays your step, and `test` is often the branch your app runs from. To land a project's work on one of them, make it the landing branch in **Settings > Rem > Landing**.

Only your own message, here or on a paired phone, can name a branch for a task's work. When Rem starts a task from queued work, such as a finished task's result or a workflow, the task lands on the project's landing branch as usual.

**One task can stay on its branch.** Ask for one task's work to stay on its branch ("leave it on its branch for me to review") and Raticode lands nothing from that task.

**Ask Rem to change the settings.** Say "turn off automatic landing", "land Raticode's work on release from now on" or "go back to the default for this project" in chat, on the desktop or a paired phone. Rem applies it and its reply says what changed, before and after, such as **Landing settings changed: Automatic landing in Raticode: on → off.** Only your own message counts: a task's result, a workflow, a worker or a file can't change them. A branch change needs words of yours that name the branch, so a reply steered by something Rem read can't take a few unrelated words of your message as the request. A release branch (`main`, `master`, `stage` or `test`) is never set from chat: choose it in **Settings > Rem > Landing**, with `Raticode rem landing set`, or as the project's landing branch decision (*new in 0.7.0*). A project's branch changes as its landing branch decision, recorded as yours with **chat** as where you asked. `Raticode rem landing` does the same from the CLI (see [Landing from the CLI](../reference/cli-rem.md#landing)).

**On a paired phone.** Raticode Mobile has no Settings > Rem screen, since the phone doesn't mirror the desktop's Rem settings. Change landing there by asking Rem in chat, as above. A project's landing branch also shows, and can be changed, as its decision on the phone's Decisions screen.

**What Rem says when work finishes.** Rem's chat sees these settings and how landing works, so it doesn't ask you to review and land work Raticode lands itself. A task's update in chat is told what Raticode did after the review: **landed on** the branch, with the commit, or **stays on** its branch with the reason. That outranks the worker's own result, which is written before the review and so can still say nothing has landed.

### Raticode runs the project's check itself

New in 0.6.0.

When a project has a decided check command (topic `checks.fast`), a develop or maintain task's own claim that it ran the checks isn't the proof. Before the review, Raticode runs the command itself on the task's work: the worktree branch the worker created, Rem's temporary worktree, or the project when the work was done in place.

**A fresh worktree of the commit that lands.** Raticode doesn't run the command in the task's folder (the worktree branch the worker created, Rem's temporary worktree, or the project when the work was done in place) as it is. It reads the commit that lands from the project's repository, as Raticode recorded the work: the tip of Rem's temporary worktree branch, the tip of the branch the worker's worktree skill created, or the project's own commit for work done in place. It never asks the task's folder, since a worker can point that folder's `.git` file at another commit. Raticode makes a new detached git worktree of that commit in Raticode's data folder, makes the links and copies of the project's approved [worktree setup](../studio/worktree-setup.md) there (or, without one, [links the installed packages](../studio/worktree-setup.md#installed-packages-with-no-setup) it finds from the project's lockfiles), runs the command in it and removes it afterwards. The setup's commands never run there: they run outside the sandbox and could run a script the worker committed, such as a `./setup.sh` the setup calls. Only committed files are in it, so a file the worker forgot to `git add` fails the check instead of passing it, and the worker is told so. Uncommitted edits in the task's folder aren't checked either. *New in 0.6.0.*

- **When it can't make one in a git project**, such as for a commit git can't read or check out, a repository with no commit yet, or an approved worktree setup that fails, the command doesn't run and the check fails (`ran_in`: `not_run`), with the reason sent back to the worker. It never falls back to the task's folder, where uncommitted files could help it pass. *New in 0.6.1.*
- **A setup file you haven't approved is skipped.** Nothing it names runs, and the check still runs in the fresh worktree, without its links and copies. The receipt says setup didn't run because it isn't approved yet, and the file keeps waiting for your approval. *New in 0.7.0.*
- **It runs in the task's folder only** for a project outside git, or when the project's approved worktree setup runs commands, which would run the worker's committed files outside the sandbox. The reviewer's receipt says where it ran (`ran_in`: `fresh_worktree` or `task_worktree`) and why it couldn't use a fresh worktree.
- **Nothing is left behind.** The worktree goes after the check passes, fails or is cancelled. One a crash or a backend restart left is removed at the next check and when the backend starts.
- This temporary worktree isn't one of a project's change worktrees under `.worktrees/<slug>`, and it never has a branch.

**Where it runs.** The command runs files an unattended worker just wrote, so it runs in an operating-system sandbox, the same kind a workflow's local MCP servers get:

- **No network.** It can't reach the internet or other programs on this computer. On Linux that includes your desktop session's message bus, the system message bus, keyring, SSH agent and name lookups: their sockets are hidden, since a read-only folder still lets a program connect to them.
- **Writes only to its own folder** (the fresh worktree, or the task's folder when it runs there) and a scratch folder for its temporary files and caches (`TMPDIR`, `XDG_CACHE_HOME`), which Raticode removes afterwards. Everything else, including the repository's shared `.git` folder, is read-only.
- **Credentials hidden.** The credential folders in your home folder (such as `~/.ssh`, `~/.gnupg`, `~/.aws` and your providers' sign-ins), a headless backend's secrets folder and Raticode's data folder are empty inside it, even when the task's folder contains them.
- **On Linux** the sandbox is bubblewrap (`bwrap`); **on macOS** it is `sandbox-exec`. Native Windows has none.
- **Never without it.** If the sandbox can't start (Windows, bubblewrap not installed, or a system that refuses it), Raticode doesn't run the check at all. The task goes on as before: the worker's own check receipts and the review decide, and Raticode logs why. A check that needs the network or writes outside its folder fails here, so choose a command that runs offline.

- **A failure is run once more first.** When the command fails with an exit code other than 126 or 127, Raticode runs it again on the same commit, in another fresh worktree, before sending anything back. Files the failed run wrote aren't there, so they can't make the rerun pass. A command stopped at its time limit isn't rerun. *New in 0.6.0.*
- **A failure goes back to the worker** only when it repeats on that rerun, with the command's last lines of output, before any reviewer turn. After two failed repairs the task moves to **Needs you** with the result. A recheck of the same commit reuses that confirmed failure instead of running the command again.
- **A flaky check doesn't send good work back.** If the rerun passes, the task goes to review with the passing receipt, marked flaky. Raticode keeps the first run's last lines and saves the failing test names as the project's flake record. When the first failure points at a file the change edited (a failing test's own file, or a file named in its output), the receipt names those files and the reviewer reports a should-fix finding about them, since the flake may be a race the change brought in. The reviewer also sees the failed first run's last lines and, when it ran in the task's folder, the untracked or ignored files that run left there, and treats a pass that only came after the first run left a file the code then reads as no proof. [Verified work](./usage.md#verified-work) counts these runs as **Flaky check runs**, not as first-try check failures, and once the same test flakes in two or more runs the [guardrail retro](./board.md#guardrail-retro) proposes stabilizing it. *New in 0.6.0.*
- **A pass is shown to the reviewer** as a receipt Raticode produced itself: the command, its exit code, the commit it ran on, how long it took and the last lines of its output. The worker can't write or change it, so the reviewer trusts it over the worker's own receipts and summary. A worker whose only command was, say, `ls` no longer gets through on it.
- **Only the decided text runs.** Rem can't change it; only you can, with **Change…** or **Edit answer**. A worker can't pick it either: a command a worker or Rem's chat suggests waits for you even in auto mode, and only a project scan's answer is recorded for now. Your confirmed command always runs. A command the scan found and Rem decided in auto mode runs only while auto mode is on; with auto mode off it never runs unattended, and the task falls back to the worker's own check receipts and the review.
- It waits for a free slot when **Queue tests and builds** is on, and it stops after 30 minutes.
- **When the command itself is broken.** A command that can't run at all (not found, or not executable) twice in a row reopens its decision with a card saying so. A check that fails because the work broke it doesn't.
- The Decisions list shows the last result under the command, such as "Raticode's last run of it passed on 2026-11-21."
- **A new command starts fresh.** When you change the command with **Use**, **Change…** or **Edit answer** (or OK an edit you asked Rem for in chat), its failures count from zero again, and the Decisions list on desktop and phone drops a last run of the old command. Only runs of the command as it reads now show. *New in 0.6.0.*

### Results link their evidence

New in 0.6.2.

Every worker is told to link the evidence files it produced, such as screenshots, screen recordings, reports and logs, in its final answer, as links to their full paths. Rem's update when the task finishes links them too, apart from saved reports, which show as cards. Each linked file then shows as a tile under the message; see [Files Rem links to](./attachments.md#files-rem-links-to). This is part of Rem's built-in instructions for everyone, not a memory you have to save.

### Code changes name their proving test

New in 0.6.0.

A develop or maintain task's worker, including a bug fix or a [Guardrail ticket](./board.md#guardrail-retro), is asked to write one of two lines in its result:

- `Proving test: <test name>` for a test that fails before the change and passes after it, or an existing test that already covers the change. The worker runs it, so its name shows in a command it ran or in the output of Raticode's own check.
- `Not testable here because <reason>` when no test can prove the change on this computer, such as one that needs a real phone or an account the computer doesn't have.

The reviewer looks for the named test, run and passing, in Raticode's own runs of it (below), Raticode's check output or the worker's command receipts. It judges a not-testable reason on its merits and turns down one a test could cover. A missing line, a test it can't find in either place, or a reason that doesn't hold fails the review, and the work goes back to the worker with what's missing. Research, conversations and errands aren't asked for one, since they don't change code.

A Guardrail ticket asks for two receipts as well: the new test or check failing on the mistake its cited runs hit before the fix, and passing after it. The reviewer looks for both. A Guardrail ticket that only adds a pointer line to `AGENTS.md` isn't asked for them, since nothing can fail on one line of text.

**Raticode runs the proving test itself.** The worker's word that its test fails before the change and passes after it isn't the proof. Before the review, Raticode runs the named test twice, in the same sandbox as [its own check](#raticode-runs-the-project-s-check-itself) and each time in a new temporary worktree it removes afterwards:

- **Before the change**: the commit the work started from (where its branch left the landing branch, found from that branch's history even after the work landed), plus only the test files the task added or changed. The new test is there; the change it tests isn't.
- **After the change**: the task's commit.

Both commits come from the project's repository and the branch Raticode recorded, as for its own check, never from the task's folder's `.git` file. *New in 0.7.0.*

The reviewer sees both runs (each commit, exit code and last lines of output) as a receipt the worker can't write, and trusts it over the worker's own claim. A test that fails before and passes after proves the change. One that also passed before only shows an existing test still passes: the receipt says it did not fail before the change, and the reviewer accepts that only for an existing test that already covers the change, never as a bug fix's or Guardrail ticket's before-and-after receipts. One that doesn't pass after fails the review.

- **What it can run**: a pytest test written as its node ID (`tests/test_totals.py::test_rounding`) and a Node test file for `node --test` (`frontend/src/totals.test.js`, run from the folder with its `package.json`). pytest runs with the project folder's or the main repository's own `.venv` when there is one, the same Python for both runs, never one inside the task's worktree. Work whose commit adds files under `.venv` isn't run. pytest itself always loads from that environment, so a `pytest` folder in the project can't stand in for it, and a pass counts only when pytest's own results hold the named test alone: each result's real file, class path and name must match it (a test named without parameters matches each of its parametrized runs), every one of them must pass, none skipped, and no other test may appear. A run that only lists tests (`--co` in `addopts`), deselects the named test and runs another, or runs a same-named test from another file reads as *not found*.
- **What counts as a test file**: files named like `test_*.py`, `*_test.py`, `conftest.py` or `*.test.js` / `*.spec.ts`, and any file in a test folder such as `tests`, `test` or `__tests__`.
- **When it can't run it**, such as for a name that isn't one of those, a test file the work never committed, work with no commit of its own, a worktree setup with commands, a task with no landing branch, a task folder whose `.git` file doesn't name its own worktree in the recorded repository (the reason names the mismatch) or a computer where the sandbox can't start, the receipt says *not run by Raticode* with the reason, and the reviewer looks for the test in the worker's receipts and Raticode's check output as before.
- The same test on the same commits isn't run again when the work is checked again. Each run stops after 10 minutes.

### Phone tests run on Raticode's own emulator

*New in Raticode 0.8.0.*

Rem's unattended work and every review run their shell in a sandbox with a private `/dev` and no network of their own, so a worker or reviewer can't start an Android emulator there: there's no `/dev/kvm`, and the computer's adb can't be reached. Raticode doesn't loosen that sandbox or run Gradle with your full access. Instead the worker names the test and Raticode runs it itself, on a private headless emulator. This is the **emulator lane**.

- **Ask during the turn.** A develop or maintain worker or reviewer has a `rem_device_test` tool with one call, `run_device_test`, that takes an Android instrumented test's full class name, such as `dev.raticode.mobile.RemConversationThreadUiTest`, or one method of it (`…RemConversationThreadUiTest#timesReadAsInRemsChat`). A worker's call builds its folder as it is, uncommitted changes included. A reviewer's call builds a fresh worktree of the work's commit, read from the repository and branch Raticode recorded for the task, never from the task folder's own `.git` file, so the review never writes to the work. A task folder whose `.git` names another repository isn't built, and the receipt says why. The call returns pass or fail, the last lines of output and the screenshots, after a few minutes.
- **Name it in the result.** A worker that writes `Device test: <class name>` in its result gets one more run before the review, on a fresh worktree of its commit, like the [proving test](#code-changes-name-their-proving-test). The reviewer sees that run as a receipt the worker can't write, and trusts it over the worker's own claim. A test that doesn't pass on the committed work fails the check it backs. The same test on the same commit isn't run again while its screenshots are still there.
- **Screenshots.** The lane passes `screenshots=true` to the test and copies every PNG it leaves in `/data/local/tmp` on the emulator, up to 20, into the run's [evidence folder](./attachments.md#where-workers-save-evidence) under `device-test`. Each PNG is read and written through open files, never through a link: a link the build leaves among its screenshots, or one the worker plants in its evidence folder, is skipped or replaced, never followed. The reviewer is told to open them, and they count for the [screenshot review](#ui-changes-are-checked-from-screenshots) like screenshots the worker's result links. The phone app's tests save them with `Screenshots.take`.
- **What the box allows.** The lane runs in the same bubblewrap box as [Raticode's own check](#raticode-runs-the-project-s-check-itself), with only `/dev/kvm` added to its private `/dev`. It has its own network with nothing but loopback, so the emulator, its adb and the test can't reach your phones, other emulators, the computer's adb or the internet. It writes only to the Gradle project it builds and to its own folder under `/var/tmp/raticode-device-tests-<user id>`, which holds its temporary files, the emulator's throwaway disk and a fresh adb key. Writes to `~/.gradle` and to the emulator's own folder land in that folder too, so neither changes. Gradle runs `--offline` without a daemon, so the libraries must already be in `~/.gradle`. The build never changes git: the project's own `.git`, and the git folders of every repository nested in it, are read-only in the box, so a build script can't plant a hook or a `core.fsmonitor` setting that your next `git` command would run. A project whose `.git` is a link, or whose nested repositories Raticode can't follow, isn't built. *Fixed in Raticode 0.8.0.* Every account on the computer can write to `/var/tmp`, so the lane uses its folder only when the folder belongs to you and no other account can read or write it (mode 700), and isn't a link. Otherwise the test isn't run, and the receipt names the folder and tells you to remove it, or `chown` it to your account and `chmod 700` it. Each run's overlay folders are always new; if one is already there, the run stops. *Fixed in Raticode 0.8.0.*
- **The emulator.** It's the `Raticode_Pixel_8_API_36` virtual device from the Android SDK in `~/Android/Sdk` (or `ANDROID_HOME`), started with `-read-only -no-window -no-audio -no-snapshot`. No window opens and no sound plays. One lane runs at a time on the computer, in a test slot, and each run stops after 40 minutes.
- **Clean-up.** When the test ends, the emulator is stopped, everything started in the box ends with it, and the lane's folder is removed. A folder left by a crash is removed by the next run.
- **When it can't run**, such as on macOS or Windows, without `/dev/kvm`, without the Android SDK or that virtual device, or for a name that isn't a full class name or isn't under any `src/androidTest` folder, the receipt says *not run by Raticode* with the reason, and the reviewer judges from the worker's own receipts. The tool isn't offered where the lane can't run.

### UI changes are checked from screenshots

*New in Raticode 0.7.1.*

With the screenshot review on, when develop or maintain work changes anything a user sees, the review looks at it. Reading the diff isn't enough to pass it. This covers every project Rem works in: the desktop app, the phone app, the website and any other project's screens.

- **It's off by default.** Turn it on in **Settings > Rem > Commits and landing > Check UI changes from screenshots**, or with `Raticode rem screenshot-review set on` (`set off` turns it off, `show` says which). The setting covers every Rem's tasks on this computer. The phone app doesn't show it, like the landing settings. While it's off, workers and reviewers aren't asked for screenshots, the reviewer gets no list of changed UI files, and no work goes back for missing or failing screenshots. A change applies from the next worker turn and review; a review already running keeps the setting it started with. Agent tokens can read the setting but can't change it, so a worker can't turn off the review of its own work. In Raticode 0.7.1 the review was always on. *New in Raticode 0.7.2.*

- **Which changes count.** Before the review, Raticode lists the files the work changed since its branch started, read from git, and picks the ones that change a screen. Style sheets, HTML, Vue, Svelte, JSX and TSX components, SVG icons, templates and the phone app's layout, drawable and values resources count by their name. A code file counts when its text draws a screen: a React import or `className`, DOM calls, an Electron window, a Compose `@Composable`, SwiftUI or a Python UI toolkit such as Streamlit. Each language is read for its own signs, so a Python or Kotlin file that only holds a page's HTML in a string doesn't count. *Changed in Raticode 0.7.2.* Tests, fixtures, build output and Markdown pages never count. The reviewer gets the list. When it sees a UI change the list missed, the same rules apply.
- **The worker goes first.** A develop or maintain worker is asked to take screenshots of each screen it changed, open and look at them, fix what looks wrong, and link the final ones in its result.
- **The reviewer takes its own.** It captures each changed screen in the state the task is about and opens every screenshot with its file-reading tool. It also opens the worker's screenshots: those in the run's [evidence folder](./attachments.md#where-workers-save-evidence) and every image the worker's result links, which Raticode lists in the review's instructions. *Changed in Raticode 0.7.2.* Only the file-reading tools listed below count, because they show the reviewer the picture. A shell command that prints the file doesn't count, and neither does any other tool that names it, such as one that writes, edits, searches for or lists the file, a tool search, a skill, an MCP tool, or a call that only asks another agent to look at it. *Changed in Raticode 0.8.0.* When the reviewer hands the look to an agent it starts with its Agent tool, that agent's own Read counts.
- **Every provider's reviewer counts.** Raticode sees the look in the review's tool calls: Claude Code's Read, Codex's image viewer, Cursor's and OpenCode's read tools, Copilot's view, Grok's read calls and Antigravity's read_file (view_file before agy 1.5.25). A read that failed, such as of a file that isn't there, never counts. Codex doesn't report image views in its output, so Raticode reads them from Codex's own session log for that turn, in the account's Codex folder. A look counts in any turn of the review, including the reply in which the reviewer restates a verdict Raticode couldn't read, and the screenshot may be named by its own path, a link to its folder or a `file://` address. In Raticode 0.7.1 a Claude Code or Codex reviewer's look wasn't seen, so their reviews sent UI work back until the task was blocked: Claude Code reports the file a Read opens and the Read's success in separate steps of the same call, and Raticode checked each step on its own, and Codex reports no image views in its output at all. *Fixed in Raticode 0.7.2.*
- **Every provider's reviewer can take and open them.** A review is read-only, and it runs [write-limited](../advanced/security.md#what-unattended-turns-on-cursor-copilot-opencode-antigravity-and-grok-can-write) on Cursor, Copilot, OpenCode, Antigravity and Grok: the disk is read-only apart from the review's own folders. Inside that limit a Cursor, Copilot or OpenCode reviewer now keeps its shell, so it can take its own screenshots, but still has no tools that change files; before, it had no shell, so it couldn't take any. A Copilot reviewer may open its screenshot folder and the worker's evidence folder; before, Copilot refused both, since they're outside the project. Copilot 1.0.114 and later end their output in a new way, which Raticode read as an unfinished turn, so every Copilot task and review failed; that's fixed too. A Grok reviewer's shell runs only the commands Grok's own settings approve, since Raticode never approves Grok's tool requests for it; a command Grok would ask about stops the review. Cursor and Antigravity reviews need the API-key sign-in described under [sign-ins these turns can't reach](../advanced/security.md#what-unattended-turns-on-cursor-copilot-opencode-antigravity-and-grok-can-write). Pick an OpenCode model that reads images: OpenCode reports a read of an image as successful even when its model can't see it. *Fixed in Raticode 0.7.2.*
- **Nothing opens on your screen.** Worker and reviewer capture headless: a headless Chromium or Playwright page for web pages, Electron with `--ozone-platform=headless` or the project's hidden-display launcher for a desktop app, and the project's screenshot tests or an emulator started with `-no-window` for a phone app. No window appears and nothing takes focus, even while you play a game. Both wait until the screen has finished loading, since a blank or half-drawn screenshot shows nothing.
- **Problems send the work back.** A regression in what was already there, a broken, clipped, overlapping, cramped, unreadable or ugly layout, or a screen that doesn't do what the task asked fails the screenshot review. The work goes back to the worker with each problem on its own line, naming the screen, and the reviewer's other feedback in the same message. This counts toward the two repairs, and the work doesn't land while it fails.
- **A reviewer that can't take its own judges the worker's.** Where the review runs, there may be no display, no emulator or no screenshot tool, such as a phone change reviewed without `/dev/kvm`. The reviewer then opens the screenshots the worker's result links and passes or fails the UI from them. Only screenshots the worker took during the task count, not ones left from earlier work. Once the reviewer has opened them, the work isn't sent back for screenshots the worker already took, even when the reviewer says it couldn't check the UI. Before, such a phone change went back on every review until the task stopped in **Needs you**. *Fixed in Raticode 0.7.2.*
- **No screenshots, no pass.** When the reviewer couldn't take screenshots and opened none of the worker's, the work goes back so the worker can supply them. A review that passed the UI without opening a screenshot, or ignored the changed UI, is checked once more in a fresh review session before anything goes back. What goes back then says which part was missing: no screenshot at all, or screenshots the reviewer opened that the worker's result doesn't link, which the worker clears by linking them.
- **Screenshots in Raticode's data folder still count.** A link into Raticode's [data folder](../advanced/security.md) gets no tile, so a screenshot the worker saved there and linked used to count as not linked: the work went back saying the result doesn't link them, the worker linked the same files again, and the task stopped as the same send-back twice. Before the review, Raticode now copies each PNG, JPEG, GIF or WebP image, up to 25 MB, that the worker's result links from the data folder into the run's [evidence folder](./attachments.md#where-workers-save-evidence), and the reviewer is told to open the copies. It reads each one once, never through a link, and copies only images changed since the task's run started, and only from a worker you watch, since a sandboxed worker can't write the data folder. It never copies a file in a [credential folder](../advanced/security.md#credential-folders-no-agent-can-reach), a browser or editor profile, or with a secret-looking name. A screenshot it can't copy goes back with the real cause: the message says the files are in Raticode's data folder and names the evidence folder to save them in. Such a send-back is Raticode's doing, not the work's, so twice per run it doesn't count toward the two repairs and the same send-back again doesn't stop the task. After that it counts like any other. *Fixed in Raticode 0.8.0.*
- **No asking for what the sandbox can't make.** The worker runs in a sandbox like the reviewer's, so the reviewer never asks it for a screenshot that sandbox blocks or that needs a tool the thread doesn't have on, such as Browser, and never for one "when Browser is available". The reviewer lists the screens it couldn't capture, and why, apart from the problems it saw, and only the problems go back to the worker. A worker whose sandbox can't take screenshots either writes `No screenshots:` and the reason in its result. When the reviewer couldn't take its own and the worker linked none for that reason, the UI passes, and the finished task says it wasn't checked from screenshots and why. A screen neither of them could capture, such as a website page with Browser off, is judged from its source and build instead of failing the review. Before, these reviews sent the reviewer's own capture failures back to the worker as problems until the task stopped. *Changed in Raticode 0.8.0.*
- **A review's miss doesn't send the work back.** When the worker's result links screenshots that exist and the review passed the UI without opening any of them, the worker has done its part and can only send the same result again. Raticode reviews it in one more fresh session, and if that review doesn't open them either, the task stops in **Needs you** naming the screenshots, without a repair. **Run again** reviews it again. *New in Raticode 0.7.2.*
- **Only the final screenshot is kept.** A pass counts only for a PNG, JPEG, GIF or WebP image, up to 25 MB, that belongs to the work and that the reviewer opened in that review. An image belongs to the work when it's in the reviewer's own screenshot folder or the run's evidence folder, or when the worker's result links it, wherever it was saved: a worker may save screenshots where its test ran them, such as `/var/tmp`. A copy the reviewer made of a screenshot it opened, such as with `cp` into its own folder, counts as opened, since it holds the same picture. Before, only the two folders counted and the copy didn't, so a phone change whose emulator screenshots were linked from `/var/tmp` was sent back on every review and stopped as the same send-back twice. *Fixed in Raticode 0.7.2.* When the work is accepted, Raticode copies the reviewer's chosen final screenshot into the run's evidence folder as `final-ui-screenshot` with the image's own extension, such as `.png`, and removes the reviewer's other screenshots, including those of failed rounds. The work thread gets a **Final screenshot of the reviewed UI** entry from the reviewer, Rem's update when the task finishes links it as a tile, and a ticket the run worked on lists it under [Evidence](./board.md#evidence).

The reviewer's summary in the work thread says whether the changed UI looks right and lists the problems it saw. Research, conversations and errands don't get a screenshot review, since they don't change code.

### Findings and the project's standards

New in 0.6.0.

Next to its verdict on each check, the review lists **findings**: problems it saw, each on one of two axes.

- **Task** (`spec` in the reviewer's answer): the work misses or breaks something the task asked for.
- **Standards**: the change goes against the project's written standards.

For a develop or maintain task, the review is told where the project's standards file is: `CODING_STANDARDS.md` in the project's top folder, or `CONTRIBUTING.md` when there is none, or `AGENTS.md` when neither exists. Raticode gives the path, not the text, and the reviewer reads the file and judges only the lines the change added or changed. A standards file or glossary that the change edited, or that isn't committed, is flagged to the reviewer as the worker's own text: it judges the work by the landing branch's version instead. A file that is a link is named only when it leads to a file inside the project. A project with none of the three and no [glossary](#shared-words-the-project-s-glossary) gets findings on the task axis only. Research and errand reviews don't get a standards axis.

Each finding has a severity, which decides what happens to the work:

| Severity | What happens |
| --- | --- |
| **Blocker** | The work goes back to the worker with the finding, even when every check passed. It counts toward the two repairs. |
| **Should fix** | The work goes back once per run, while repairs remain. After that, should-fix findings are kept as notes and the run can finish. |
| **Note** | Never sends the work back and doesn't count toward the two repairs. Notes are saved on the run and shown under **Notes** in the task sheet, where you can read what the reviewer would tidy later. |

When the work also goes back for another reason, such as a failed check or work that hasn't landed, the findings go with it, so one repair covers both. A review whose findings list can't be read is run again rather than passed, so a blocker isn't lost to a typo.

#### Later reviews only send back what's left

The first review judges the work on everything it finds. Each review after a review sent the work back is told it is a later round and gets what the last review sent back. In a later round the work goes back only for:

- a finding the earlier review sent back that the repair left unfixed or only partly fixed,
- a regression: something that worked before the task's change and doesn't now,
- a problem the repair introduced: a bug in lines the repair added or changed, or a security problem, such as missing authentication or a logged secret, anywhere in code the task added,
- an acceptance criterion that fails as written, or a failed check, proving test or device test.

A new problem the later review finds, such as an edge case no review named before, doesn't send the work back. It is kept with the run's notes, starting "Follow-up, found after the first review", so it can become a follow-up ticket, and it stays on the run through the remaining rounds. The reviewer marks each finding as earlier, regression, introduced or new; a security problem or a bug in the repair's own lines is never new. A finding it doesn't mark counts as new, unless the last send-back already held its explanation word for word. Before, every review could send the work back for a new case, so a run spent its two repairs on edge cases each review found fresh and then stopped in **Needs you**. *Changed in Raticode 0.8.0.* A repair for a failed check, a missing report or an answer Raticode couldn't read happens before any review, so the first review after it is still the first round and judges everything. *Fixed in Raticode 0.8.0: before, such a repair made the first review a later round, so a worker that first failed a check could have a blocker the review found turned into a note.*

**The same send-back twice stops the task.** Raticode's own reasons for sending work back are fixed sentences, such as a review that passed the UI without a screenshot it could show, or work that isn't on the task's branch. When one comes back word for word after the worker's repair, the repair couldn't clear it, so the task stops at once instead of spending its second repair on the same words. It moves to **Needs you**, and Rem's update quotes the sentence that came back. The reviewer's own findings and the problems its screenshots showed, which come as a list, keep the usual two repairs. *New in Raticode 0.7.2.*

### Shared words: the project's glossary

New in 0.6.0.

A project can list the words it uses in a `GLOSSARY.md` file in its top folder (an older `CONTEXT.md` works too when there's no `GLOSSARY.md`). A table with four columns works well: the term, what it means, its name in code, and words to avoid for it. Raticode's own source has one in its top folder.

When the file exists, Raticode points workers and the reviewer to it instead of copying it into their prompts:

- **Workers** get one line in their instructions with the file's path, asking them to read it before naming anything users see or anything new in code. None of the file's text is sent, so a long glossary costs nothing until a worker opens it.
- **The reviewer** of a develop or maintain task gets the file's path on the standards axis, next to the standards file. A new name the change adds that uses a word the glossary marks to avoid, or a second word for a term it already lists, is a standards finding. It is a **Should fix** or a **Note**, never a **Blocker**, so wording alone sends the work back at most once. Names that were already there aren't findings.

Raticode reads the file once per run, so a task that adds or edits the glossary keeps the same instructions until its next run.

## Long waits and time limits

Rem stops a worker's turn when it has been silent for **20 minutes**, and any turn after **2 hours** in total, even an active one. Silent means no output from the provider. A test, build or browser run that goes through **Queue tests and builds** counts as activity while it runs or waits for a slot (not on Windows). Background shell jobs, `sleep`, `gh run watch` and other quiet commands don't count, and stopping the turn ends them too.

A stopped turn leaves the task **Couldn't finish** with "showed no activity for 20 minutes" or "reached Rem's 120-minute turn limit". Its thread, provider session and worktree are kept, so asking Rem to continue picks up where it was. Reviews have the same limits.

### Waiting for CI and other outside jobs

Workers are told to check outside jobs in the foreground in short rounds: a status check about every minute, stopping at the first failed job and after at most **9 minutes**, then check again. For anything longer they put the task to sleep.

### Sleeping tasks

*New in Raticode 0.5.4 and Raticode Mobile 0.34.0.*

A worker waiting for something outside Raticode, such as a 40-minute CI run, can put its task to **sleep**. It says what it waits for and when to check again, then ends its turn. Rem then:

- frees the task's worker, so other tasks can run, and keeps its thread, provider session and worktree
- wakes it at that time in the same thread, telling the worker its wait is over so it checks again
- reviews the work only after the worker's final answer. Sleeping is never a result.

| Limit | Value |
| --- | --- |
| One sleep | 5 to 120 minutes |
| All sleeps of one run | 12 hours by default; the worker can ask for up to 8 days |
| Wakes per run | 60 |

A sleep that would pass either limit is refused, and the worker is told to finish or report what is still pending. A sleep found over a limit when its turn ends stops the task as **Couldn't finish**, with "Waited 12 hours for … and it never finished". Asking Rem to continue gives it a fresh budget.

**While it sleeps**, the task stays under **Working on** with a moon, what it waits for and its next check. The task shows how many times it woke and how much of its wait budget is used.

- **Wake now** wakes it straight away. It starts as soon as a worker is free. Sleeping work Rem started on its own doesn't count against self-work's thread limit.
- **Stop current run** ends it, as for any task.
- **Pause** wins over a sleep. A paused sleeping task keeps its wait. On **Resume** it wakes at once if its check time has passed, otherwise it sleeps until then. Time paused doesn't use its wait budget.
- A message in its thread, a follow-up from Rem or an edit to the task wakes it with that message instead. The wait budget starts again.
- After a restart it keeps sleeping, and one whose time passed wakes on the next check. If Raticode closed between the worker asking to sleep and its turn ending, the task still sleeps, and the worker is told to check what it already did.
- Tasks that [wait for it](#start-a-task-after-another) keep waiting.
- A linked board ticket moves to **Blocked** ("Blocked: sleeping") while it sleeps and back to **In progress** when it wakes. Each stretch of sleeps adds one entry of each to its timeline, however often it wakes.

Workers get the sleep tool in work and repair turns. Reviews keep their own wait for a future event (see [How work is checked](#how-work-is-checked)). A sleep starts only when a turn ends: no provider can be paused in the middle of a turn. A provider that can't use Raticode's task tools gets only the instructions for checking in short rounds.

The phone shows sleeping tasks and **Wake now** once both apps are updated. `Raticode rem tasks wake TASK_ID` wakes one from the [CLI](../reference/cli-rem.md#tasks-and-runs).

### Provider problems and usage limits

A temporary provider problem, such as an overloaded service or a dropped connection, is retried in the same phase after 30 seconds, 2 minutes and 5 minutes. The retry starts a fresh provider session that reads the thread so far.

*New in Raticode 0.6.0.*

When a worker or review hits its provider's **usage limit** ("You've hit your usage limit", "Weekly limit reached"), retrying a few minutes later can't help. Rem waits for the limit to reset instead:

- The task goes back to waiting and holds no worker. Its status says when it tries again, such as "Waiting for the provider's usage limit to reset at 15:02 (1 of 6)".
- When the provider names the reset ("resets 3pm", "try again in 2 hours"), Rem tries again 2 minutes after it. Otherwise it tries every 30 minutes. A reset more than 6 hours away is checked again after 6 hours.
- After 6 waits it stops the task as **Couldn't finish**, saying the usage limit was still reached. Asking Rem to continue starts with a fresh count.
- An empty credit balance isn't a usage limit. It stops the task straight away, because waiting won't fix it.

*New in Raticode 0.8.0.*

When a worker or review fails because its provider's **sign-in ran out** (Claude Code: "this login reached its time limit … Run `claude auth login` to sign in again"), Rem waits for you to sign in again instead of stopping the task:

- The task goes back to waiting and holds no worker. Its status says "Waiting for you to sign in to Claude Code again". It never counts as **Couldn't finish** for this, so Auto mode doesn't use up its restarts on it.
- Other tasks on that provider wait the same way, and self-work starts nothing new on it. Its status says "Holding new work: Claude Code needs you to sign in again."
- Rem posts one message in its chat for each time a sign-in runs out, pointing to the **Sign in** button in [Settings > Providers](providers.md). It doesn't repeat it while the same sign-in stays out.
- The tasks start again by themselves once the sign-in works: when a call to that provider answers, or when Rem's own sign-in check (`claude auth status` for Claude Code, or the account's check for an [account](providers.md#several-accounts)) finds it signed in. Rem checks every 2 minutes while it waits. For a sign-in it can't check this way, such as Codex's default sign-in, the next task tries the provider again after 30 minutes.
- Only a call that answers on the same sign-in ends the wait for good: the account the task used, or the default sign-in. If the sign-in check says the provider is signed in, or a call on another account or in Rem's chat answers, but the task still fails to sign in, Rem doesn't post another message. After 3 such waits it stops the task as **Couldn't finish**, saying the check and the provider disagree. Sign in again, then ask Rem to continue; that starts a fresh count. A different account whose sign-in runs out gets its own message.
- A [ticket](board.md) that ended **Blocked** only because its provider's sign-in ran out, such as one blocked by those 3 waits or before this release, doesn't use up self-work's tries to get it going again. Self-work leaves it blocked while the provider waits for your sign-in, with a "Waiting for the sign-in" entry on its timeline, then starts it again in a new thread once the sign-in works, if that's within 24 hours of the block. A ticket blocked longer ago stays Blocked until you move it. That restart doesn't count toward Auto mode's 3 tries, even for a ticket that already used them up on the sign-in. It happens once per lapse: a ticket that blocks on the same sign-in again counts its next tries as usual.

*New in Raticode 0.8.1.*

When a provider's app **doesn't offer the task's model**, the task waits instead of stopping. This happens when a restart finds an older copy of the app that doesn't know a new model, or before you update the app:

- The task goes back to waiting and holds no worker. Its status says "Waiting for Claude Code to offer claude-opus-5-6; trying again at 15:02". It tries again after 5 minutes, then less often, up to once an hour. A try only asks the app for its models, so it uses no tokens. A review that hits this keeps the worker's finished turn.
- Rem posts one message a day in its chat for each missing model. It names the copy of the app Raticode used, and a newer copy if nvm has one. To choose a copy yourself, set [Settings > Providers > App location](providers.md).
- After about three days it stops the task as **Couldn't finish** with the reason. A model that can never run on the provider, such as a Claude model on Codex, stops it at once.

Rem also warns before a Claude Code sign-in runs out. When the default sign-in or an [account](providers.md#several-accounts)'s sign-in has less than 3 days left, Rem posts one message in its chat, such as "Claude Code's sign-in ends Sun, Dec 13 at 2:05 PM. Sign in again before then …", so you can renew it before overnight self-work fails on it. It posts once per sign-in: refreshing providers or checking sign-ins again doesn't repeat it, and signing in again starts a new sign-in with its own end date. Rem reads the end date from `claude auth status` when you refresh providers or check accounts' sign-ins, and when self-work checks an account. *New in Raticode 0.8.0.*

A sign-in that ran out is one of the provider problems Rem can't fix by trying again, with a provider down for maintenance, one that stays down or overloaded after its retries, and a provider app that isn't installed. For any of them, a Rem with [fallback providers](./rems.md#fallback-providers) moves its work to the first one that works, for 4 hours, and runs the failed task again there. A Rem without any stops its self-work and says why, without stopping other Rems. A task blocked because its provider stayed down or under maintenance says "The provider was down or under maintenance", and Usage › Verified work counts it as **Provider down or under maintenance**. *New in Raticode 0.8.0.*

## Capacity

**Worker limit** sets how many workers run on this computer at once: Rem tasks, self-work, phone turns and work from other desktops. 0 is Auto, which picks a number from this computer's cores and memory. Paused runs don't take a slot. From 0.6.0 it's on this computer's row in **Settings > Computers** (see [Where work runs](#where-work-runs)), and **Settings > Rem** points there.

Rem's tasks, self-work included, can run as many turns at once as the worker limit allows; chat threads and phone chats have 8 of their own, so busy chats never hold a task back and a full queue of tasks never holds a chat back. A task that finds no room for its next turn, as just after you lower the limit, waits in the queue ("Waiting for room to start its next turn") and starts again by itself, in the same phase, once a turn frees up. *Changed in 0.6.2.* Before this, a limit above 8 let tasks start that then stopped straight away with "Too many active Rem turns, or backend is stopping".

Work you ask for goes ahead of [self-work](./board.md#your-work-comes-first): when both don't fit, the lowest-priority self-work pauses to make room, one for each task of yours, and picks up again as soon as a thread is free.

One message can start, resume or follow up on many tasks at once: up to 20 new tasks and 50 changes to existing ones in a single reply, such as "resume all the blocked tasks". Every one of them is queued straight away and starts as workers free up, in turn, until all have started; you don't need to say "continue". Self-work's **Max threads** doesn't limit them, even when they are tasks self-work started earlier, because you asked for them. The worker limit above still does. *Changed in 0.6.2.* Before this, one reply could change at most 5 tasks and start at most 5 new ones, so Rem resumed five and waited for "continue" for the rest.

**Queue tests and builds** makes tests, builds and browser test runs from all of Rem's tasks wait for a free slot, so many agents can work without overloading the computer.

### Computers and their load

From 0.6.0, Raticode keeps a list of the computers it can run work on: this computer and each desktop paired with it. Each one has an ID, a name, a state (online or offline), a worker limit and a load reading. Each new start of Rem work uses the list to pick its computer (see [Where work runs](#where-work-runs)).

| Field | What it means |
| --- | --- |
| Worker limit (`max_threads`) | On this computer, the same number as **Worker limit** in Settings › Computers. 0 picks one from the cores and memory. A paired desktop reports its own; one on an older Raticode shows it as unknown. |
| Running (`running_threads`) | Workers running now: Rem tasks and phone turns. `running_by_kind` splits them by kind, such as `rem` and `phone`. A paired desktop on an older Raticode doesn't share the split, so it shows only its total, and one older still counts only the work other computers sent it. |
| What's running (`running_work`) | This computer only: what each running worker is, oldest first, as `kind` and `label`, at most 20. The label is the Rem task's title, *phone turn*, or *work from* and the sending desktop's name. Paired desktops share counts only, never titles, so theirs is empty (`null`). |
| CPU and memory pressure | How hard pressed the computer's CPU and memory are, from 0 to 100%. Each system has its own source (see the table below). A reading the system doesn't give is blank. |
| Workers that fit (`effective_threads`) | The worker limit, lowered while pressure is high. Up to 20% pressure changes nothing. From there to 80% the number falls in a straight line to one worker. Pressure never raises it above the limit. |
| Room (`capacity`) | New workers the computer can take now: workers that fit minus workers running. An offline computer has no room, and neither has one that is short of memory while a worker runs there (see the memory hold below). |
| Memory hold (`memory_hold`) | Why the computer takes no new worker for want of memory, such as `0.9 GB available` or `swap is 85% full`, or empty. |

Where each system's readings come from:

| System | CPU pressure | Memory pressure | Free memory |
| --- | --- | --- | --- |
| Linux | How much of the last ten seconds tasks waited for a CPU (`/proc/pressure/cpu`) | How much of the last ten seconds tasks waited for memory (`/proc/pressure/memory`) | `MemAvailable` in `/proc/meminfo` |
| macOS | The run queue beyond the core count, from the one-minute load average | The system's memory pressure level (`kern.memorystatus_vm_pressure_level`): normal is 0, warning 50 and critical 90 | Free plus inactive pages from `vm_stat` |
| Windows | Busy time from `GetSystemTimes` since the last reading, at least a second apart. 80% busy or less is 0, 90% is 50 and 100% is 100, so the workers that fit start to fall above 84% busy and reach one at 96%. The first reading after Raticode starts is blank. | Memory in use from `GlobalMemoryStatusEx`, on the same scale: 80% in use or less is 0, 90% is 50 and 100% is 100 | Available physical memory from `GlobalMemoryStatusEx` |

On Linux, swap at least 80% full holds new workers back. *New in 0.7.0:* macOS holds them back at its warning memory pressure level, and Windows while 80% or more of the memory and page file it can promise (its commit limit) is in use. Before, only Linux had such a hold. The Linux-only parts are the systemd slice, the per-command scopes, stopping leftover processes and clearing `/tmp`; see [Claude Code's sandbox](./board.md#claude-code-s-sandbox) on the board page. With **Queue tests and builds** on, a test or build also waits for its slot while another one runs and memory pressure is 20% or more, so on a Mac at the warning level, or on Windows with 84% or more of memory in use, they run one at a time.

Paired desktops share their worker limit, running workers and their counts by kind, pressure and memory hold with each other along with their fleet status, every 30 seconds while they can reach each other. A desktop on an older Raticode doesn't share them, and its numbers show as unknown until it's updated. A paired desktop is online while its fleet status is fresh, and offline once it stops answering. When it comes back, it's online again at the next check, but it has room for only one new worker for its first 60 seconds back (`rejoining`), so its whole limit doesn't fill at once.

See the list with [`Raticode computers list`](../reference/cli-headless.md#projects-devices-computers-and-live-threads), `GET /api/computers`, or the phone protocol's `computers.list` read. Change this computer's limit with **Worker limit** in Settings › Computers, `Raticode computers set N`, `POST /api/computers` or the phone protocol's `computers.set` action. A limit set from the CLI or the phone stays until you pick a different number in **Worker limit**. Change a paired desktop's limit in Raticode on that desktop. On the phone, open **Usage › See computers** ([Raticode Mobile](../mobile/workspace.md#desktop-settings-usage-and-the-developer-log)).

### Where work runs

From 0.6.0, Rem has a placement: the strategy for picking computers from the list above. Every start of Rem work (a task, self-work, or a run started from chat) uses Rem's placement to get a computer before its worker starts.

| Strategy | Where a new start goes |
| --- | --- |
| `overflow` (the default) | The first computer with room, in your order of computers: it fills one computer up to its worker limit, then moves on to the next. |
| `balanced` | The computer with room whose running workers are the smallest share of its worker limit. On a tie, the one earlier in your order. |
| `manual` | Only the computers you assign, one or more, in your order. Never any other computer. |

Assign computers only with `manual`. Raticode refuses a placement that names a computer it doesn't list, or a manual placement with no computers, and says why.

A desktop you unpair after assigning it stays in the placement and shows under `missing_computers`. The next save of that placement has to leave it out.

Work starts only on this computer for now, so a `manual` placement whose computers don't include this computer leaves its work nowhere to start. Raticode still saves it, and its `notice` says so, for example *Rem's work starts only on this computer for now, so with only Desktop B picked, every task waits. A waiting research or conversation task can still go to Desktop B when you pick Run there.* `notice` is empty for every other placement.

Your order of computers decides which one `overflow` fills first. A computer you pair later goes to the end until you move it. Raticode refuses an order that names a computer it doesn't list.

See the placements with `Raticode computers placement` or `GET /api/computers/placement`. Change one with `Raticode computers place rem manual --computer ID`, or `POST /api/computers/placement` with `consumer` (`rem`), `strategy`, and for manual, `computers` and `shared`. Set the order with `Raticode computers order ID ID...`, or `POST /api/computers/placement` with `order` alone. Placements and the order are saved in `computers.json` in the data folder.

How a start gets its computer:

- Your own Rem runs go first: tasks you start or run, chat requests and follow-ups, tickets you move to **In progress** and your scheduled tasks. While one waits for a worker on a computer, nothing else claims a worker there. Self-work pauses as many of its tasks as yours need, counting everything running on the computer ([Your work comes first](./board.md#your-work-comes-first)). When a worker frees up, your run gets it. Self-work comes after. Phone turns never wait for this.
- No start takes a computer past its worker limit. Rem tasks, phone turns and work sent from other desktops all count on the computer they share. Each start takes its worker at the moment it starts, counting the workers running right then, so two starts at the same moment can't both take the last one.
- Your own turns are the exception to the limit: a request from your phone, or a turn in a thread you chose to run on this desktop from another desktop. They count toward it, but wait only for your other such turns, so other work never holds them back.
- Every start waits while the computer is short of memory: less than 1.5 GB free, or swap at least 80% full. The memory hold applies to every start except your own phone and remote-thread turns: Rem tasks, self-work, your own Rem runs and work another desktop sends. It holds only once a worker already runs on the computer, so the first worker always starts. Waiting work shows *Waiting for free memory (0.9 GB available)*, or *Waiting for free memory (swap is 85% full)*, on the task and in the job status sent back to the other desktop. Workers already running keep running. A paired desktop under the hold shares it in its reading, so it has no room for this computer's work meanwhile. A desktop on an older Raticode doesn't share it and is placed as before.
- Work another desktop sends here waits for room like everything else. While this computer is full it stays accepted, not running, and the job status this computer sends back says *Waiting for a free worker on Workstation* (this computer's name). It starts as soon as a worker frees up.
- Self-work reads the same room before it starts anything, so it starts no more tickets than Rem's computers have room for, and says which computers are full when there is none (see [Room on Rem's computers](./board.md#room-on-rem-s-computers)).
- An offline computer is skipped, and so is one that hasn't shared its worker limit.
- High CPU or memory pressure lowers how many workers fit (see **Workers that fit** above), so a computer can be *busy* below its worker limit, for example *Workstation is busy (2 of 4 running)*. This counts for every start: work sent from other desktops takes its workers against the lowered number too. A computer that just came back online takes one new worker for its first 60 seconds.
- If Raticode can't read the list of computers, queued runs wait and say why, for example *Waiting for the computers' reading: …*, instead of starting without it.
- When no computer has room, the start waits, and the task shows why, naming each computer, for example *Waiting for a free worker: Workstation is full (4 of 4 running: 3 Rem tasks, 1 phone turn)*. It never runs somewhere else without saying so.
- The computer is picked when a run starts and doesn't change while it runs. A run that resumes, such as after a sleep or a restart, goes back to its computer if it can still use it, and waits there if that computer is only full. If its computer is offline, unpaired or no longer assigned, a new one is picked and the run says why it moved. A run on a paired desktop never moves: its work is there, so while that desktop is offline it waits with *Waiting for Desktop B to come back; this run's work is there*.
- Each run keeps the computer it was placed on, the strategy and the reason (`placement` on the run), so you and Rem can see where it ran. A task you pinned to a computer also has `chosen_by: user`.

Rem's workers run on this computer. The one exception is a research or conversation task you pin to a paired desktop (see [Run a task on a paired desktop](#run-a-task-on-a-paired-desktop)); every other start skips paired desktops. Until you set an order, your order of computers is this computer first, then paired desktops.

#### Run a task on a paired desktop

*Experimental, new in 0.6.0. Backend, API and CLI only.* You can pin a Rem task to one computer when you create it: `Raticode rem tasks create --computer ID`, or `computer` in `POST /api/rem/tasks`, with an ID from `Raticode computers list`. The task then runs only there, whatever Rem's placement says. Pinned to this computer, any task runs here as usual. Pinned to a paired desktop:

- Only research tasks and conversation tasks can go there for now. A develop, maintain or other task pinned to a paired desktop is refused when you create or edit it: *Only research and conversation tasks can run on another computer for now; a develop task changes files, so it runs on this computer*.
- That desktop has to pass every check below for this task, including **Run threads from this desktop** on there for this computer. Pinning reuses that switch; nothing new is granted. Until every check passes, the task waits with the first one it fails, and never runs on this computer instead.
- When they pass, this computer sends the whole task: its type, title, full prompt and checks. A prompt can be up to 40,000 characters, and the prompt and checks together up to 62 KB. A longer task fails with the reason instead of being cut.
- That desktop creates a task for its own Rem in its matching project, pinned to itself, so it never sends the task on to another computer. Its Rem starts it under that desktop's own **Worker limit** and counts it as `rem`, using that desktop's own provider sign-in. While that desktop is full, the task waits there, and this computer shows why.
- This computer keeps a stand-in run that shows *Running on Desktop B*. It holds no worker here. When the task finishes there, the stand-in shows its final answer and the path of the report it saved, relative to that project, such as *Report saved on Desktop B: reports/findings.html*. The report stays on that desktop.
- **Stop** (or `Raticode rem runs cancel`) sends the stop to that desktop, which stops its run there. The stand-in shows *Stopping on Desktop B* and settles as stopped once that desktop reports the task stopped. A stand-in can't be paused. If that desktop is unpaired, Stop settles here and says the task may still be running there.
- After this computer restarts, the stand-in carries on with the same task there. It reads the task's status and never sends it again.
- That desktop's usage history keeps every provider call under its own account. This computer adds one usage row for the whole run, with the provider and model that ran it and that desktop's computer ID. It counts toward the task's own usage, never toward this computer's accounts.

Only a task you pin goes to a paired desktop. Nothing moves there on its own.

#### Run waiting work on a paired desktop

*Experimental, new in 0.6.0.* When this computer is full and a paired desktop has a free worker and passes every check below for a waiting start, the waiting work suggests it: *Desktop B has room: Run there*. Nothing starts there until you pick it. No setting starts work on a paired desktop without your pick.

- **A Rem task.** Only a research or conversation task that waits for a worker gets a suggestion, because those are the tasks a pin can hand over. It shows under the waiting reason in the task's details on the desktop, on the task's screen on the phone, and in `Raticode rem runs show RUN_ID --output text`. **Run there** (or `Raticode rem runs run-there RUN_ID`, or the phone's **Run there**) pins that run to the desktop, so it runs there as that desktop's own Rem task, as described in [Run a task on a paired desktop](#run-a-task-on-a-paired-desktop). Its placement record says `chosen_by: user`. The pick makes it your own start: self-work's pace and daily cap don't count it.
- A suggestion goes away when the work starts here, when that desktop no longer has room or passes the checks, or once you pick it. **Run there** is refused when the suggestion has gone or names another computer.
- Only you can pick. Rem and agent tokens are refused.

#### Whether a start could run on a paired desktop

*New in 0.6.0.* Each start checks every paired desktop for itself and skips it with the first check it fails, in the computer's own words. These checks only read what the other desktop allowed. They never grant anything. A paired desktop could take a start only when all of these hold:

| Check | Reason when it fails, for a desktop named Desktop B |
| --- | --- |
| It is paired directly with this computer, not through another desktop | *Desktop B isn't paired directly with this computer* |
| It is online | *Desktop B is offline* |
| It has shared its worker limit | *Desktop B hasn't shared its worker limit* |
| It has answered with the projects it shares | *Waiting for Desktop B to share its projects* |
| Its Raticode is new enough to say which repository each project is | *Update Raticode on Desktop B so it can say which of its projects match* |
| **Run threads from this desktop** is on there for this computer, with at least one project open | *Desktop B hasn't allowed this computer to run work there* |
| It allows the start's provider for this computer's work | *Desktop B doesn't allow Claude Code for this computer's work* |
| The start has a project, and that project is a git repository here | *This work has no project to match on Desktop B*, or *notes isn't a git repository here, so no project on Desktop B can match it* |
| Exactly one project there is the same repository | *Desktop B has no open project matching Raticode*, *Two projects on Desktop B match Raticode*, or, for a moment after it opens a project, *Waiting for Desktop B to read its projects' repositories* |
| For a Rem task you pinned there: it is a research or conversation task | *Only research and conversation tasks run on other computers for now* |

When every check passes, a research or conversation task you pinned to that desktop runs there. For any other start the reason is *Desktop B could run this work in its Raticode project, but work doesn't start on other computers yet*. With the default `overflow` the start runs on this computer. With `manual` and only paired desktops it waits with these reasons.

The same repository means the same root commits, so every clone matches wherever its folder is. Paired desktops send each other a hash of a project's root commits, never its folder path. When two projects there are clones of the same repository, the one whose folder has the same name wins. Otherwise neither does. A start never falls back to another project on that desktop. Desktops ask each other for their projects every 30 seconds along with their status. An older desktop that can't answer stays paired and works as before. It's listed with *Update Raticode on Desktop B*.

#### Settings › Computers

*New in 0.6.0.* Desktop **Settings › Computers** shows the same settings with buttons.

- The section starts with where work runs today: *Work starts on this computer for now. A paired desktop takes work only when you pick Run there on waiting work.*
- **Your computers** lists this computer and each paired desktop in your order. Each row shows the name, online or offline, running workers out of the worker limit with what kinds they are, such as *4 of 4 running: 3 Rem tasks, 1 phone turn*, room for new workers and, while it's online, CPU and memory pressure. A paired desktop on an older Raticode shows only its total. This computer's row has **What's running**, which opens to list each worker by name: a Rem task's title, a phone turn or work from another desktop. The up and down arrows move a computer in the order.
- This computer's row has **Worker limit**: how many workers run here at once, counting Rem tasks, self-work, phone turns and work from other desktops. 0 is Auto, and the row says the number Auto picks from this computer's cores and memory. Change a paired desktop's limit in Raticode on that desktop. **Settings > Rem** has a line pointing here.
- An online paired desktop also says why no work from this computer can run there, such as *Update Raticode on Desktop B so it can say which of its projects match* or *Desktop B hasn't allowed this computer to run work there*. Once those checks pass, it lists the projects and providers it shares with this computer. The checks that depend on the start, its provider, project and worker, show on the waiting work. `GET /api/computers` has the same line as `work_reason`, and each paired desktop's `catalog`.
- **Where work runs** has a row for Rem, with a strategy menu: **Fill one computer, then the next** (`overflow`), **Spread evenly** (`balanced`) or **Only computers I pick** (`manual`). A change saves at once.
- **Only computers I pick** shows a checkbox for each computer, and a **Shared** checkbox beside each one you pick. Nothing is saved until at least one computer is picked.
- When Raticode refuses a change, such as a computer another placement holds without sharing, the reason shows under that row and your picks stay so you can fix them.
- A computer unpaired after you picked it shows under its row as missing. Uncheck it to save that placement again.
- An **Only computers I pick** placement without this computer shows its `notice` under its row as a warning, because its work waits everywhere (see [Where work runs](#where-work-runs)). The phone's **Where work runs** tab shows the same line under the placement, and `Raticode computers placement --output text` prints it under the table, after the placement's name.

- **Suggestions are pick-only.** A waiting Rem task can suggest a paired desktop with room (see [Run waiting work on a paired desktop](#run-waiting-work-on-a-paired-desktop)), but no strategy or setting here sends work to a paired desktop on its own. Automatic placement on paired desktops stays off until these two-desktop checks pass, each run between two real paired desktops:
  1. A handed-over task runs on the other desktop and its answer, report path and usage come back to the stand-in here, counted once.
  2. **Stop** here stops the run there, and the stand-in settles as stopped.
  3. After either desktop restarts, the stand-in follows the same task there and never sends it twice.
  4. While the other desktop is offline the run waits for it with the reason, and never runs here instead.
  5. The other desktop refuses work it shouldn't take (no **Run threads from this desktop**, a task type that changes files, a provider it doesn't allow), and this computer shows the refusal.
  6. Work from another desktop takes a worker under the receiving desktop's **Worker limit** and waits there while it is full, so neither desktop goes past its limit.

On the phone, **Usage › See computers › Where work runs** shows and changes the same placements ([Raticode Mobile](../mobile/workspace.md#desktop-settings-usage-and-the-developer-log)).

## Rem's decisions

When Rem or one of its workers needs you to decide something, it brings you one recommended answer with the evidence behind it, never a bare question. Raticode records your answer under the project and a topic, so the same question isn't asked twice.

New in 0.6.0.

- **Recommended answer first.** A question shows as a card: the question, **Rem recommends** with its answer, one line of evidence (a file, a quote from a file, a command the worker ran, or a commit) and up to three other options. Raticode checks the evidence itself: a cited file must exist in the project, a quote must appear in its file, a command must have run in that task and passed, and a commit must exist. A command counts only when it ran as itself: on its own, or as one step joined with `&&` or `;` (such as `cd app && pytest -q`). A command that only mentions it doesn't count, such as `echo pytest -q` or `grep 'pytest -q' AGENTS.md`, and neither does one in a pipe, such as `pytest -q | tail -5`, because a pipe passes or fails with its last command. *Changed in Raticode 0.8.0.* Evidence that fails the check is dropped.
- **No bare questions.** A reply that asks you something without a recommendation and checked evidence is sent back once. If it fails again, Raticode builds the card itself, titled **Rem couldn't settle this. Here is what it found.**, with what the worker found and any answer Rem had, marked as not checked. Only a question about credentials, an account, a payment or something only you can do may come without a recommendation, and then it says what Rem already tried.
- **Use this or Change.** Choose **Use this** to take the recommendation, or **Change…** to give your own answer. The task that stopped for the question continues with your answer; you don't have to repeat it in its thread. You can also answer in chat ("yes, use that", "go with pytest instead"), and Rem records it. That works only for a question still waiting for you, and only with words from your own message; a decision already made changes through [a card you press **OK** on](#ask-rem-to-change-a-decision).
- **Turn down or forget.** **Turn down** tells the task that asked to skip that part, finish everything else and say what is left. **Forget** on a question that is still waiting or queued does the same, as a withdrawn question, and its card in chat says **You withdrew this question**, on the desktop and on a paired phone.
- **Asked once.** Before a card is shown, Raticode looks up the project and topic. If it's already decided, the worker gets the recorded answer instead. Two workers asking the same thing share one card, and a project shows at most three open questions at a time. A fourth question is kept as itself, **queued** with no card yet, and the task that asked it waits on that question, not on one of the others. When you answer, turn down or forget one of the three, the oldest queued question gets its card. In chat, Rem says a new question is queued behind the ones already waiting.
- **When a decision is asked again.** Rem asks again on its own only when a file its evidence cited has changed, or a decided command failed twice in a row; the new card says which. You can also choose **Ask again** on a decision. Either way the old answer stays in force until you choose: workers keep using it, Raticode keeps running a decided check command, and the new card counts toward the project's three (it is queued behind them when they're full). Your card says **You asked again** and shows the old answer as **Current answer**, with **New answer…** to replace it and **Keep current answer** to close the card. For the check command, landing branch and decision folder, Ask again also reads the project's files again, and what they say now becomes the card's recommendation. Other decisions come back with no recommendation. To stop using an answer right away, such as a check command that no longer runs, use **Edit answer** to fix it or **Forget** it instead: Ask again keeps it running until you answer. New in 0.6.0.
- **Workers use them.** Every worker in a project gets a short index of the decisions in force for it, and Rem's chat sees them for the projects in the window. Fact decisions, such as the landing branch (`branch.integration`), the check command (`checks.fast`) and the decision folder (`decisions.folder`), are always listed in full. Each decision record follows as one line: its ID, topic, the first sentence of its decision and its file, where its paths and full text are. Records fill the rest of about 4,000 characters, the ones that match the task first; when some don't fit, the index ends by saying how many were left out and that they are in the decision folder. Reviewers still get the full text of every record whose paths a change touches. New in 0.6.0. See [How the work is held to decisions](#how-the-work-is-held-to-decisions).

### How Rem finds the answers

New in 0.6.0.

Before Rem asks you how a project works, Raticode reads the project. A **project scan** looks for three answers, with no model call, and runs nothing:

| Topic | What it looks for | Where |
|---|---|---|
| `checks.fast` | The command that shows the work is sound before it lands | Lines in agent and contributor docs (`AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, `README.md` and similar) that say to run a command before landing, merging or opening a pull request; commands CI runs; check scripts such as `scripts/check-*`; test, check and lint scripts in `package.json`, `Makefile`, `justfile` and `pyproject.toml`; and the test command of the build tool the project uses (`tox`, `nox`, `cargo`, `go`, Gradle) |
| `branch.integration` | The branch finished work lands on | How many branches were merged or fast-forwarded into each local branch, docs that say where work lands, the enabled worktree skill's description, the remote's default branch and the branches CI runs on |
| `decisions.folder` | A folder of decision records the project already keeps | Numbered Markdown records with a status, in any folder |

Each candidate keeps the exact line it came from, which becomes the recommendation's evidence, and the next best ones become the other options. Commands that install, fix, format or publish never count as checks. Raticode adds no tool, folder or branch of its own: a project that names none gets no question.

- **When it runs.** Automatically when a project's first develop or maintain task starts, for topics that have no entry yet, so it never brings back a question you answered, turned down or forgot. And whenever you ask: **Look for answers in this project** at the foot of the Decisions list, **Look again** on a decided entry on the phone, or `Raticode rem decisions scan`.
- **What happens to what it finds.** Each answer goes through the same decisions as any of Rem's questions. With auto mode off it waits for your **Use this** or **Change…**. With auto mode on, Rem records it as its own provisional answer and keeps working.
- **Only the scan or you set these three.** Raticode acts on these answers itself: it runs the check command, checks work landed on the branch and writes records to the folder. So a worker or Rem's chat asking about `checks.fast`, `branch.integration` or `decisions.folder` never gets a provisional answer, even with auto mode on. Its question waits for your **Use this** or **Change…**, and in auto mode the worker carries on without it and says what's left. The scan, which reads only the project's own files, still records its answers as provisional in auto mode.
- **It never changes a decision.** A decision in force stays as it is. If the scan finds the same answer in files that have since changed, it only refreshes the evidence, so editing `AGENTS.md` doesn't ask you again. If it finds a different answer and the decision's evidence changed, that answer waits for you as a proposal to replace it. An answer you turned down is never brought back.

### Auto mode decides for you

With self-work on and **Approve its own backlog tickets** turned on in the **Self-work** group of Rem's [settings pane](./rems.md#each-rem-s-settings), Rem confirms its own decisions, the same way it approves its own backlog tickets:

- A question whose answer can be undone is decided with Rem's recommendation straight away, marked **Rem decided (auto mode)**, recorded and reused. The work keeps going. You can still **Use this** to confirm it or **Change…** it later.
- A question whose answer can't be undone, or one that would change a decision already recorded, waits for you. In auto mode the work doesn't stop for it: the worker finishes everything that doesn't depend on it and says what's left.
- Such a question sends a **Needs you** alert, once per question, because no task stops to tell you. On your paired phone it says "Rem has a question" (with the question when **Show Rem's words** is on), and tapping it opens **Decisions** on that question. `Raticode rem notices` lists it as a `needs_you` alert with the decision's ID, question, project and Rem's recommended answer. A question the project scan files, a fix for conflicting decisions, and a queued question that moves up when you settle another send the same alert. A task that does stop for a question already alerts you through its task update, so it sends no second one.
- A worker's question about the check command, the landing branch or the decision folder waits for you the same way. Only a [project scan](#how-rem-finds-the-answers) or you set those.
- Credentials, accounts and payments still need you, as before.

With auto mode off, every question waits for your **Use this** or **Change…**.

### Who can change a decision

Rem can add new decisions. It can never edit, replace or remove one on its own: Raticode refuses it, and that covers record files in the repository too. When Rem's answer differs from a recorded one, or it thinks a decision should change, it files a proposal that names the decision it would replace, and the recorded one stays in force until you approve. Only you can confirm, change, edit, turn down, ask again, retire or forget a decision, from the **Decisions** list in Rem's side pane, the Decisions screen on a paired phone, `Raticode rem decisions` (see [CLI: Decisions](../reference/cli-rem.md#decisions)), or by asking Rem in chat and pressing **OK** (below). Agent tokens and workers can read decisions but not change them.

### Ask Rem to change a decision

New in 0.6.0.

Tell Rem in chat to change a decision that's already made, such as "update D-7 so TOML is allowed for imports" or "replace the database decision with Postgres". Rem doesn't change it. Its reply carries a card showing the change, and nothing happens until you press **OK**.

- **The card shows the before and after.** It names the decision and lists each part that changes, the old text above the new: the decision itself, its question or why, and for a [decision record](#decision-records) any of its parts, paths or signal words. Raticode works out both sides from the decision as recorded, not from Rem's wording, so the card shows exactly what OK will write.
- **OK applies it.** An edit rewrites the decision; a replacement writes a new decision in place of the old one and links them, as **Replace with…** does. A record's Markdown file follows on the landing branch, and its history notes that you confirmed it in chat. **Cancel** leaves the decision as it was.
- **On the phone too.** A message you send from a paired phone gets the same card in its reply, with **OK** and **Cancel**. Changes still waiting for you also show under **Waiting for you** in the Decisions list and on the phone's Decisions screen, and `Raticode rem decisions confirm-edit E-2` or `cancel-edit E-2` press them from the CLI.
- **Only your own request makes a card.** Rem has to quote the words in your message that ask for the change, and Raticode checks they're there. A workflow asking Rem, work queued to run after a task, a task's result, a worker's reply, a screen you shared or a file never brings a card. Self-work and auto mode don't change this: Rem still can't change a decision on its own.
- **If the decision changed meanwhile.** OK applies only while the decision is as the card showed it. If it was changed since, on the phone, the CLI, the Decisions list or by a record edit, OK is refused with the reason; press Cancel and ask Rem again. A newer request for the same decision replaces the card still waiting.
- **Removing a decision** still happens with **Forget** in the Decisions list, or **Retire** for a [decision record](#retire-a-record) whose file is in the repository.

### Plan with me

New in 0.6.0.

Ask Rem in chat to plan something with you, such as "plan offline sync with me" or "grill me on the auth design". Rem works out the decisions the work rests on and asks you about them one small batch at a time, then turns your answers into tickets. Rem never starts a plan on its own: only your own message asking for one, on the desktop or a paired phone, does.

- **Questions are decision requests.** Each question is an ordinary [decision request](#rem-s-decisions): Rem's recommended answer, evidence Raticode checked and up to three other options. A question whose evidence can't be checked is left out, and Rem's reply names it. One whose topic is already decided counts as answered.
- **A few at a time.** The project's usual limit of three waiting questions applies, so you see the first ones and the rest are queued behind them. Each queued question gets its card as you answer, turn down or forget one.
- **Always yours to answer.** Plan questions wait for you even with [auto mode](#auto-mode-decides-for-you) on. Answer them with **Use this**, **Change…** or **Turn down** in the Decisions list or on the phone, or in chat ("yes, use that").
- **Grouped under the plan.** In the Decisions list and on the phone's Decisions screen, a plan's waiting questions sit under its title with how many are answered, such as **Offline sync · 2 of 5 answered**, and a line such as **2 more come up as you answer**.
- **Then tickets.** When the last question is settled, Raticode hands the plan back to Rem once, with every answer, as a message in Rem's chat marked **Your plan's answers**. Rem files the work on your board as thin end-to-end slices: each ticket is a small change you could see working on its own, says when it is done, lists the earlier slices it waits for, and starts with the decision IDs it rests on, such as **Rests on D-12, D-14**. A slice without a way to tell it's done isn't added, and Rem's reply says so. Turned-down and forgotten questions are left out.
- **Answers go only to the work that rests on them.** Unlike the check command or the landing branch, a plan's answers aren't sent to every worker and every chat turn. A worker gets an answer when its task names that decision or the plan: a slice that starts **Rests on D-12, D-14** gets those two, and one marked **(plan P-3)** gets all of the plan's answers. Rem gets the same ones when it answers that worker's question. Rem's chat lists a plan's answers while you are still answering its questions and until it is handed back; the hand-back message carries every answer itself, and later chat turns leave them out. They still count everywhere else: they stay in the Decisions list on the desktop and the phone, and self-work research still lists every plan's answers, so an idea it names as contradicting one isn't added (see [Self-work keeps to decisions](board.md#self-work-keeps-to-decisions)). An answer Rem keeps as a [decision record](#decision-records) is listed like any other record. New in 0.6.1.

### Decision records

New in 0.6.0.

Some decisions are about how the code is built, such as "Workflows are written in Rattish, never TOML". Rem keeps those as **decision records**: short Markdown files in the project's own repository, so you, every worker and any reviewer read the same text. They are part of the same decisions as everything else, listed in one place.

- **Where they live.** In the folder the project already uses for decision records (topic `decisions.folder`, found by the [project scan](#how-rem-finds-the-answers)), or `.raticode/decisions/` when it has none. You can change the folder like any decision.
- **What a record holds.** A title, the decision in one or two sentences, and optional parts: Context, Options we didn't choose, Consequences and How we check it. It can also name **paths it applies to** (globs such as `src/rattish/**`), **paths a change must never add** (such as `**/*.toml`) and **signal words** that suggest a proposal contradicts it. Paths are relative to the project root and keep their dots: `.github/workflows/**` covers only `.github`, and `./` or `/` at the start is dropped, so `/secrets/**` means `secrets/**`. Signal words match whole words in any case, so `rust` flags "use Rust here" but not "trust". A list in the front matter may be written inline, as `forbids: ["**/*.toml"]`, or with one `- ` item per line under the key. Files use front matter like [MADR](https://adr.github.io/madr/); existing records with a `## Status` section are read as they are.
- **How they reach the repository.** Raticode commits each record on the project's [landing branch](#changes-land-on-the-project-s-branch), one file per commit, as the repository's own author. It never touches your other files: a checkout of that branch moves only when it has no uncommitted changes. Otherwise the record shows **Not in the repo yet** with the reason. Raticode tries again within about a minute of the checkout becoming clean or the branch moving, and also when you change a decision or a task starts in the project. Opening or refreshing the Decisions list only reads the record files and never commits. A project with no landing branch decision keeps its records in Raticode until it has one.
- **Edits outside Raticode count.** The file is the wording that counts. Edit a record in your editor and commit it on the landing branch, and the Decisions list shows the new text, marked **Edited outside Raticode**. Workers get it on their next run. A record file you add yourself shows up as a decision record too. Its line says where it came from instead of **You decided**: **Read from the repository: added in 1a2b3c4d5e6f by Sam Lee on 2026-03-04.**, naming the commit that first added the file on the landing branch, that commit's author (never an email) and its date. Once you confirm or change it in Raticode, it says **You decided** again. `Raticode rem decisions show` says the same, and so does Raticode Mobile 0.37.0 and later. New in 0.6.1. A file only becomes an existing decision when that decision is a record still waiting for its file: one naming the ID of another decision, such as the check command or the landing branch, is read in as a record of its own and never changes that decision. A change a Rem task made is never taken as yours: Raticode doesn't read it in, puts the approved text back with its own commit, and a record file a task added is ignored. Until that commit lands, for example while the landing branch checkout has uncommitted changes, the record says **The file differs from the approved text; Raticode puts it back when the checkout is clean**, and its history shows **Raticode Kept the approved text** with the file the task changed. While a task in the project is still running, a changed record waits until it has finished.
- **What each path matches.** Next to every Applies to and Never touch path, the record shows how many files tracked on the landing branch it matches, counted at the branch's newest commit. An Applies to path that matches no file shows **matches no files**, which usually means a typo or a folder that moved: until a change adds a file there, no change brings the record to a reviewer. A Never touch path that matches files shows **matches N files that exist now**: those files are already there, and any change to them fails the check below. The **Add a record**, **Edit wording** and **Replace with…** forms show the same warnings while you type, but they never stop you saving, since a path can be planned before its files exist. The phone's record page shows the counts too, and its Edit and Replace with… forms warn about the paths the record already had; a path you type there is counted once it is saved. `Raticode rem decisions show` prints each count, and `Raticode rem decisions paths` counts paths before you save them. A project with no landing branch decision has nothing to count on, so its paths show without counts. New in 0.6.0.
- **Who writes them.** Rem may add a new record: with auto mode on it is recorded as **provisional** and written straight away; otherwise it waits for your **Use this**. Rem never edits, replaces or removes a record on its own; when you ask it to in chat, the change waits for your **OK**. Raticode only rewrites a record's file after a change you made, and a worker that edits the decision folder fails Raticode's check (below).

#### Retire a record

New in 0.6.0.

A record whose file is already in the repository has **Retire** where other decisions have **Forget**, in the Decisions list, on the phone's record page and as `Raticode rem decisions retire`. Forget is refused for such a record and says to use Retire, because retiring commits a change to the file: a Forget never makes a commit you didn't ask for. Before 0.6.0, `forget` retired such a record too. Deleting it wouldn't stick: the file is still on the landing branch, so the next read of the folder would bring it back as a new decision with a new number.

- **The decision stays, closed.** It moves to **History** marked **Retired**, with a **Retired** entry in its own history. It keeps its ID, so nothing gets a new D-number.
- **The file stays and says so.** Raticode rewrites the file with `status: rejected` in its front matter and commits it on the landing branch like any other record change, as **Retire decision D-7**. The file isn't deleted, so the repository keeps a record of what was once decided. If the landing branch checkout has uncommitted changes, the file is rewritten once the checkout is clean; until then, Raticode still matches the old file to the retired decision.
- **Work stops using it.** Workers no longer get it in their list of decisions, reviewers no longer check changes against it, and its paths and signal words no longer block anything.
- **Retired is final in Raticode.** A retired record has no Forget. To bring it back, add a new record, or edit its file yourself and set `status: accepted` again: an edit you commit outside Raticode counts, as above.
- A record that isn't written yet, and every decision that isn't a record, still has **Forget**, which deletes it.

### How the work is held to decisions

New in 0.6.0.

When a develop or maintain task in a project with a landing branch finishes a turn, Raticode compares the files it changed since that branch with the decisions in force, before any review:

- **Raticode's decision check.** A change inside the decision folder, or one that adds or modifies a path a record forbids, fails with no model involved. The changes are counted from the landing branch's tip when the task started, so work the worker already fast-forwarded into that branch is still checked. Other work that landed meanwhile isn't counted against it, and a record edit you commit on the landing branch while the task runs stays yours. Every other new commit counts as the task's, including one the worker made without `git commit`. The work goes back to the worker with the record it broke; after two failed repairs the task is blocked with the reason. This needs no sandbox, because it only reads git. Like [Raticode's own check](#raticode-runs-the-project-s-check-itself), it reads the work's commits from the project's repository and the branch Raticode recorded, never from the task's folder, whose `.git` file a worker can point at another repository. Only uncommitted and untracked files come from the folder itself. When that `.git` file doesn't name the folder's own worktree in the recorded repository, the check fails with the reason, and the paths the recorded branch adds are still checked. *New in 0.7.0.*
- **The reviewer checks the records that apply.** Each record whose paths the change touches goes to the reviewer in full, as an added check. A record the reviewer finds broken sends the work back even when every acceptance criterion passed. One it couldn't confirm sends it back too, except in auto mode, where it is noted as not verified.
- **Conflicting decisions get one clean fix.** If two decisions can't both hold, Rem doesn't try to satisfy both. The reviewer or Rem reports the conflict with one recommended replacement, which waits for you as a single card, auto mode or not: **Use this** replaces every decision it names with the new one. Until then the work that depends on them is set aside and the rest goes on.
- **Self-work can't work around a decision.** Self-work is held to the decisions in force at four points, all checked by Raticode with no model involved. See [Self-work keeps to decisions](board.md#self-work-keeps-to-decisions) for what you see on the board.
  1. **Writing tickets.** A ticket self-work research proposes is not saved to the board when it contradicts a decision: it names the decision in its own list of conflicts, or its title, description or finish line contains one of a record's signal words. The report and Rem's chat update name the idea and the decisions it contradicted.
  2. **Pulling from Backlog.** A Backlog ticket that contradicts a decision is never moved to To do. It goes to **Blocked**, marked **Violates decisions** with the decision IDs and the reason.
  3. **Starting a ticket.** A ticket is checked again as it starts, from To do, from Backlog or because you moved it to In progress. One that contradicts a decision is blocked and marked the same way, and no worker starts.
  4. **Review.** The decision check above also fails work done for a ticket that now contradicts a decision, for example one you added while the task ran. The task stops blocked, with no repair round, and the ticket is marked.
- **No exceptions for itself.** Only you can change a decision. A request Rem files that would set one aside never applies on its own, even with auto mode on: one that names a decision in force, uses a record's signal words, covers paths a record forbids, or asks for an exception, waiver, override or bypass waits for you as a conflict, with a note saying which decision it would weaken. The worker is told to keep to the decisions meanwhile.

### The Decisions list

The **Decisions** section sits under **Objectives** in Rem's side pane and shows a count only when something waits for you. It has four parts:

- **Waiting for you**: questions with Rem's recommendation, decisions Rem made in auto mode, proposals to replace a decision and conflict fixes, each with **Use this**, **Change…** and **Turn down**. Changes you [asked Rem for in chat](#ask-rem-to-change-a-decision) show here too, with their before and after and **OK** and **Cancel**. Questions past a project's three cards show as one line, such as **2 more queued**. Questions from a [plan](#plan-with-me) sit under the plan's title with how many are answered. Under each question one line says who asked it, when, and what waits on it, such as **Asked by REM-249 · 21 Nov · REM-249 waits for this**, or **… went on without it** when the task that asked carried on, as it does with [auto mode](#auto-mode-decides-for-you) on. Who asked is a ticket key, or the task's title when it has no ticket, or **Rem's chat**, **Project scan**, **Self-work** or **you** (after Ask again). Click the line to open the task. New in 0.6.0.
- **How Rem works here**: one line per decided project fact, such as the check command and landing branch, with **Edit answer**, **Ask again** and **Forget** in its menu.
- **Design decisions**: the decision records in force. Each opens on its decision, with the paths it applies to and its other parts folded. **Edit wording** changes the text and parts (with a one-line note kept in its history); **Replace with…** writes a new decision that replaces it, and both stay linked. **Retire** closes a record whose file is in the repository (see [Retire a record](#retire-a-record)).
- **History**: replaced, turned-down and retired entries, folded.

Click any decided or closed line to open it. It shows why, who decided it and when (**You decided on 2026-11-19.**, **Rem decided (auto mode).**, that Raticode carried it over from what it already did, or which commit added a record file it read from the repository), every piece of evidence with its excerpt, Raticode's last run of a decided check command, and a folded **History** list, newest first. Each history row has its date, who acted (**You**, **Rem** or **Raticode**), what happened, such as **Asked**, **Confirmed**, **Edited**, **Replaced by D-9** or **Kept the approved text**, and the note when there is one, such as the reason you gave for an edit. Raticode keeps the last 20 entries per decision. New in 0.6.0.

It shows the current project's decisions, with a switch for all projects, **Look for answers in this project** to run a [project scan](#how-rem-finds-the-answers), and **Add a record** to write a design decision yourself. A record that isn't in the repository yet, whose file a Rem task changed (**File differs**), or that was edited outside Raticode, says so on its line. A conflict fix shows **Replaces D-3, D-5** and why they conflict. A decided check command shows Raticode's last run of it, and a decision carried over from what Raticode already did says so when you open it. On a paired phone, the Decisions screen opens from Rem's menu next to What Rem remembers, and a task update in Rem's chat carries the same card with **Use this** and **Change**.

## What Rem remembers

**What Rem remembers**, in the Rem options menu, lists the facts and preferences Rem saved. You can add, edit, forget or copy them, and pick a mode:

| Mode | Uses them | Saves new |
| --- | --- | --- |
| **On** | Yes | Yes |
| **Paused** | Yes | No |
| **Off** | No | No |

A reply that saved or changed a memory shows a note with **Undo**. Text that looks like a password, key or token is never saved.

*Changed in Raticode 0.8.0.* **Undo** keeps a memory if you later edit its words, move it to another project, or set, change or remove its end date. For example, if a reply saved two memories and you moved one, **Undo** removes only the other one. The note says **Partly undone** and lists what Rem kept and removed. **Undone** means Rem reversed every change. **Nothing undone** means it skipped them all.

If one reply corrected a memory twice, **Undo** restores the words from before that reply. Rem keeps older corrections when it can’t tell whether you edited the memory later. **Undo result unavailable** means an older reply recorded that you used Undo without recording which changes it reversed.

**Forget** on a memory asks first, on the desktop and the phone. The dialog quotes the memory and says what happens: Rem stops using it and it is erased, including from the notes under the replies that saved it, while the conversations it came from stay. Forgetting can't be undone, so **Keep as is** leaves the memory as it was. **Keep** removes the end date.

*New in Raticode 0.8.0.* If a memory's words, project or end date change while you edit it, **Save** leaves the newer memory intact. Compare **Latest saved memory** with **Your draft**. Adjust your draft and choose **Save draft**, or choose **Cancel** to keep the saved version. If the memory changes while the **Forget** dialog is open, Rem keeps it. Review the updated memory and choose **Forget** again if you still want to erase it.

### Project memories

A memory can belong to one project. New in 0.6.0.

*Changed in Raticode 0.8.0.* You can save "Use short titles" in both Alpha and Bravo. Each project's worker gets its own copy. Forgetting Alpha's copy leaves Bravo's intact. **Every project** keeps a separate copy if you add one there too.

With **Add** or in chat, Rem skips a repeat in the same project even if the capitalization changes. If the matching memory has ended, Rem tells you. To use it again, open **What Rem remembers** and choose **Keep** on that memory.

- When Rem saves a fact that names exactly one of your open projects, by its name or its folder, the memory belongs to that project. A fact that names no project, or more than one, applies everywhere.
- Rem's chat uses the memories that apply everywhere and those of your open projects. A worker task, and Rem when it answers that worker, use the memories that apply everywhere plus those of the task's own project. A task in a worktree or a subfolder of the project counts as in it. Other projects' memories are never sent.
- When there are more memories than a prompt holds (40 for Rem's chat, 20 for a worker), the ones that apply everywhere are chosen first. The project's own memories fill the space left, those sharing words with the request first, then the newest.
- In **What Rem remembers**, a project memory shows its project's name as a tag. **Show** filters the list to one project or to the memories for every project. **Edit** has an **Applies to** menu to move a memory to an open project or back to every project, and **Add** has a **For** menu.
- Memories saved before this change apply everywhere until you move them.
- On the phone, the memory list shows the same project tag. Editing a memory's words there keeps its project.

### Memories with an end date

A memory can have an end date, for a fact that only holds until a day or an event has passed. New in 0.6.0.

- When Rem saves a fact tied to a date or an event, such as a trip, a deadline or a temporary arrangement, it proposes the last day the fact applies. The reply's note shows that day, for example "Saved to memory until Jun 30", next to **Undo**. Facts that don't run out get no end date.
- The end date counts through that whole day in your computer's timezone. After it, the memory is no longer sent to Rem's chat or to worker tasks.
- An ended memory is never deleted on its own. **What Rem remembers** shows it dimmed with an **Ended** tag and two buttons: **Keep** removes the end date so Rem uses it again, and **Forget** deletes it after asking. A memory that hasn't ended yet shows an **Until** tag.
- Every memory row has **Set an end date**, which picks the last day Rem uses it. **No end date** removes a date you set, and correcting a memory's words keeps its date.
- An end date given as a date and time must include its timezone, and a day that has already passed is refused.
- On the phone, the memory list shows the same **Until** and **Ended** tags, dims ended memories, and has **Set an end date** and **Keep**.

**Clear history and tasks**, in the same menu, asks first. It stops Rem's running work and deletes its conversation, tasks, memories and worker threads. Your own threads, project files and saved reports stay.

### If Rem's database is damaged

Raticode keeps the last 3 verified copies of Rem's database, taken at startup and once a day. If the database is damaged when Raticode starts, Raticode moves it aside without deleting it, restores the newest copy and posts a notice in Rem's chat, on the desktop and on the phone, saying which copy was restored and when it was saved. Workflows, the studio and phone pairing keep running. See [Rem's database backups](../knowledge/second-brain.md#rem-s-database-backups).

See also [Global board and self-work](./board.md), [Chat and threads](./chat.md) and, on the phone, [Rem on the phone](../mobile/rem.md).
