# Changelog

This file records the major user-facing changes in Raticode. Releases through
version 0.1.3 used an earlier product name.

## 0.8.1 - 2026-12-29

Changes since Raticode 0.8.0. Update your phone to Raticode Mobile 0.43.0
as well to use phone tools, stream files and talk to Rem with the screen off.

### Added

- RT Computer Use is now in Feature Preview on macOS and Windows 10 and 11.
  It starts off. On a Mac, allow Accessibility for input and Screen & System
  Audio Recording for screenshots. Testing so far used stand-ins on Linux
  and Wine for the Windows helper. Native testing is still needed.
- In Rem's chat, follow a running task's progress and answer a worker's
  question in the task's conversation. Under **Settings > Rem > Chat and
  threads**, choose when Rem should update you.
- Open a video, PDF or other file from your computer on your phone without
  the old 10 MB limit. Jump ahead in a video while it loads. **More > Storage**
  lets you limit or clear the copies on your phone.
- Ask Rem from your phone to call or text someone, start navigation or open
  a website. Review the request on the unlocked phone. Searching Android
  contacts beyond the people you saved is off by default.
- Rem knows what RT Computer Use did, so you can ask *how did you make that
  song?* and get an answer instead of a new instruction to go and look. It
  works typed, dictated, said aloud or from your phone, for work that's still
  going, finished or from before a restart, however it was started. Rem's line
  that a goal is done now opens to what RT Computer Use said it did. The
  record leaves out screenshots, typed text and what commands printed.
- Your phone can listen for RT Computer Use's wake word itself, with the screen
  off and in your pocket: say *"Computer"* and your request, and it becomes a
  message in Rem's chat as at your desk. No sound leaves the phone before the
  word. **Read updates aloud**, off by default, speaks RT Computer Use's short
  messages through your headset, and tones say when the phone heard you or
  couldn't reach the computer. *"Computer, stop"* stops Rem even after live
  voice ended. **Talk to Rem** no longer ends when the screen turns off. If you
  say a request and *"stop"* in one breath, the phone tells you which words Rem
  didn't get.
- When RT Computer Use can't go on without you, such as at a sign-in, Rem's
  chat now names the step without you asking and waits. Take the step, then
  press **Continue** on the computer or your phone: the same goal goes on where
  it stopped. Failures, unanswered questions and turns that couldn't start say
  what went wrong and have **Continue** too.
- Raticode Mobile: tap a phone number, text message, email or map link on a page
  in the phone's browser and your phone, messages, mail or maps app opens. Other
  apps' links ask first, and a page can't open an app without your tap.
  Raticode (gecko) refused all of these before.

### Changed

- RT Computer Use's bar and your phone's card show what live voice heard until
  Rem answers, and words that didn't answer a question. A question takes the
  bar's full width, "the second one" picks a choice, and tables no longer break
  words in the middle. Rem also starts looking
  up what it needs while live voice waits for the end of your phrase.
- Raticode Mobile: the browser's address bar no longer shrinks while you read, so
  Reload and Tabs are always on screen.
- An open Second Brain page and a connected phone take far less of the
  backend's time while nothing changes, so other requests wait less. The
  minute check for broken links looks only at the files, and a phone's sync
  reads only the threads on the page it asked for.
- Rem's chat: Enter in the empty message box presses **Read now** while it
  shows, so pressing Enter twice sends a message and has Rem read it at once.
  A typed message still sends with Enter as before.
- RT Computer Use starts each live voice instruction sooner. The instruction
  now arrives with a fresh look at the screen and the installed apps it names,
  so Rem can act at once instead of asking to see the screen first. In a test
  with Codex, the median time to the first input fell from 4.6 to 2.7 seconds.
- The workflow list no longer compiles every workflow at launch and on each
  refresh. Raticode keeps what the list shows for each workflow, in memory and
  in the data folder, until its file, its registration or Raticode itself
  changes, so the list shows sooner after launch and other requests wait less.
- The backend no longer slows down with every thread and task you have. Rem's
  loop read a copy of the desktop's whole thread list for each task under way,
  four times a second. The list is now saved once, and Raticode removes the old
  copies in the background after the update.

### Fixed

- RT Computer Use respects **Stop** while Computer is off and keeps the
  conditions you add to **Continue**. Rem skips expired history even if you
  haven't started another session.
- Changing keyboard layouts while Rem holds a key on Windows or macOS no
  longer leaves the original key pressed. Windows screenshots also take
  less work to assemble.
- If a file changes during a transfer, reconnecting the phone no longer
  mixes data from the old and new copies.
- RT Computer Use carries out **mute**, **pause** and **continue** said together
  with a request, in the order you say them, and leaves them out of what Rem
  gets. "How many rats are in Raticode? Mute." went to Rem whole and didn't
  mute, because the speech model often leaves out the punctuation. "Why does the
  mute button break?" still goes to Rem as it is.
- "Don't stop" or "Why did the game stop?" no longer ends live voice, and saying
  "Resume" gives control back: the speech model often wrote it as "Resum".
- A request that ends in "mute", such as "Put the TV on mute", no longer mutes
  live voice a moment later because the word was heard twice.
- A task whose model the provider's app doesn't offer waits for it instead of
  stopping, as after a restart that found an older copy of the app. Before, it
  stopped for good, and self-work used up its tries on it within seconds.
- Self-work no longer says research *found nothing new* when that research
  never finished. It runs again an hour later instead of ending self-work.
- A task no longer lands without its new files. When the worker never added
  them to Git, the work goes back with their names. Work with nothing
  committed at all was reported as landed.
- **Stop** and **Pause** keep a task's work off the landing branch while it
  waits behind another task's landing.
- Phone: a voice message or a share that said *couldn't queue this message* no
  longer goes later as well, so trying again doesn't send it twice.
- Phone: a web page's link to another app no longer crashes Raticode when it
  names a file.
- A task whose review finds a blocker no longer lands before the worker fixes
  it. Work that passed every check went to the landing branch first, and its
  findings went back to the worker afterwards.
- When a model isn't available, the message names the version and location of
  the coding app Raticode used, and a newer copy if nvm has one. A restart
  could pick an older copy that didn't know the model.
- A version number such as 2.1.429 in a provider's message is no longer read
  as a rate limit.
- Phone: a slow connection with **Show screen** open no longer drops the
  phone's whole session. Only the newest picture waits to be sent.
- Phone: when its connection drops during live voice, Rem goes on with what
  you asked instead of stopping. A reply with many emoji no longer hides a
  waiting approval.
- Phone: listening for the wake word on a second phone no longer takes over
  live voice on the first.
- RT Computer Use: a question cut in the middle of an emoji, or a provider
  error with an impossible reset time, no longer leaves a goal stuck for three
  hours.
- Projects with hundreds or thousands of Git changes no longer freeze the
  window. The file tree and Source control's **Changes** stay quick however
  many files changed.
- RT Computer Use: live voice works with Claude Code again. In 0.8.0, Rem said
  its Computer access had ended before it could take an instruction.
- RT Computer Use on Linux: Rem's first look in a session no longer fails when
  it starts while Raticode is still connecting to the display.
- RT Computer Use, the wake word and dictation no longer lose sound while
  Raticode's window is busy, such as when Rem's chat draws a reply. Short
  words like *"Stop"* and *"Mute"* and the first words of sentences went
  missing then.
- RT Computer Use: a sentence begun right after you resume or answer Rem is
  kept when nobody was speaking before it. If you were, a pause of about 1.2
  seconds is enough, not 2.4.
- Second Brain: a note a Rem thread is still indexing no longer fails the
  desktop's background check with *database is locked*, which also stopped
  that brain from refreshing until Raticode restarted. The check tries again
  15 seconds later, indexing holds the library for less time, and Library
  health is found faster when many reports cite sources.

### Security

- Turning off phone access or unsharing a thread stops further reads of its
  files at the next access check. A pending phone action from live voice is
  cancelled when the microphone session ends or another phone takes over.
- The Android release check now scans both the APK and Play dependencies
  and checks every page of advisory results.
- A queued workflow run no longer starts after you turn its trigger off, and
  it follows the trigger's approval, limits and inputs as they are now.
- **Review command** starts nothing if the program or a file the command names,
  by its full path or from your home folder, changes while you read it. A task
  could still edit it then.
- A paired computer can't hand over a task that names no provider, which would
  have run on this computer's own choice whatever you allowed.
- Phone: a link in a message whose text names one site or IP address and opens
  another shows the site it opens, also when the text holds characters you
  can't see. Characters that change the order text is drawn in are left out.
- Phone: forgetting a computer also clears its workflow and decision alerts.
- Unattended agents can't read a credential file another program is halfway
  through saving, such as a new `~/.claude.json` or `~/.git-credentials`.
- Locking a phone always turns its microphone off, even while the window is
  busy, and stops taps and pictures that were still waiting.
- RT Computer Use: what you add when you tell Rem to continue, such as *"but
  don't delete the invoices"*, now stays with the goal. Live voice's worker
  never got those words, and other sessions lost them after one turn.
- RT Computer Use: **Continue** works only on the newest card, so an old one
  can't pass your action limit or a step you refused. A goal's own words with
  more work or a *"No, stop"* after them no longer count as *continue*, and
  **Stop** while Rem hands over newer work also ends the work before it.
- A Rem task can't work inside a repository's `.git` folder, and Rem won't open
  one as a project. Git keeps its branches, records and hooks there, and a
  change to them never shows in the task's diff.
- On Linux, a desktop notification shows its text exactly as written. Text from
  the screen, a page's title or a task could hold a link or formatting that KDE
  and other desktops showed as part of Raticode's own notice.
- RT Computer Use: an extra key no longer hides a key combination from the
  checks. `ctrl+v+a` pasted what you copied without asking, and
  `ctrl+shift+i+a` opened a browser's developer tools.
- RT Computer Use: a local path typed on its own in a browser, such as
  `/home/you/.ssh`, follows the same rules as a `file:` address. The address
  bar opens both.
- RT Computer Use: the rules for hidden files in Save and Open dialogs now
  cover X11, Windows and macOS, not only KDE's Wayland dialogs, and include
  `%APPDATA%`, `shell:` names, `AppData` and `LaunchAgents`.
- RT Computer Use: Rem's drawings can't pass for a prompt. Rem no longer draws
  or points on Raticode's own window or any other window it may not use, or
  while a password prompt, a screen lock or a question is open, and drawings go
  before Rem asks you anything.
- RT Computer Use on X11: a launcher such as rofi, a screen lock and other
  popups the window manager doesn't list are hidden from Rem's screenshots and
  the phone's preview, and refuse clicks and keys, as the apps' windows do.
- RT Computer Use: a protected window that opens while a picture of the screen
  is taken is hidden in it too, for Rem and in the phone's preview.
- RT Computer Use: more ways to name a hidden or local file are refused: the
  spellings browsers correct (`ile:`, `file;`, `~name`), quoted names, Windows'
  old and short names for `AppData`, and a name typed in two pieces. On Windows
  `ctrl` with a Cyrillic letter no longer pastes unasked.
- **Review command** shows the exact program file it will start. A program given
  by name is never taken from a project's Git checkout, `node_modules` or a
  Python environment; tools installed with nvm, pyenv or Homebrew still work.
- A worker's message no longer carries hidden or direction-changing characters,
  and Rem is told a worker wrote it, so a *yes* to it approves nothing.
- RT Computer Use no longer types control characters, which Windows edit boxes
  read as shortcuts such as paste.
- RT Computer Use on Windows and macOS: Rem never presses keys while none of
  the windows it can see has the keyboard, never clicks the macOS desktop, and
  knows more names of code editors, terminals and password managers.
- **Tidy voice messages** no longer accepts a tidied text that adds or drops a
  *don't*, *not*, *never* or *there are no*, such as *"never push to main"* becoming *"Push to
  main."* You get the words as heard.
- A deleted workflow's name, folders and inputs no longer stay in the data
  folder's saved workflow list.
- (phone) The built-in browser moves to GeckoView 162.0.2, the Firefox 162.0.2
  engine.
- The development scripts' `axios` moves to 1.22.0 for GHSA-6746-99mh-37fc. It
  isn't part of the app.
- RT Computer Use: a weak word such as *"No, don't send it"* again stops a
  batch of input already under way before its next key, so a send in that
  batch never goes out; only held controls in a game keep moving through it.
- RT Computer Use: a `file:` address Rem types into a browser must name an
  existing file, and where any link on the way leads must pass the same
  rules, so a document in a cloned project that links to a key is refused.
- The release's Python dependency audit no longer accepts an exception once
  its advisory has a fixed release, or an exception without a reason or
  listed twice.

## 0.8.0 - 2026-12-22

Changes since the `v0.7.2` tag. Raticode Mobile 0.42.0 ships alongside it from
its own `mobile-v0.42.0` tag; its changes are marked (phone) and listed in full
in `mobile/android/README.md`.

### Added

- RT Computer Use (Feature Preview, off by default): Rem can see your screen
  and use your mouse and keyboard in a thread you watch, with any provider:
  Claude Code, Codex, GitHub Copilot, Cursor, OpenCode, Antigravity and
  Grok. It needs Linux with X11 or XWayland; on KDE Plasma, Rem can also use
  a native Wayland window with your desktop's permission. macOS and Windows
  aren't supported yet. Turn on **RT Computer Use** under **Settings >
  Developer > Feature Preview**, then turn on **Computer** in a thread's
  **Thread tools, skills & MCP**. The first time, you choose **Auto mode**
  (the default, where Rem opens apps, sends messages and makes purchases
  without asking each time) or **Manual mode** (you allow each request);
  both stop for a warning. A bar on screen shows what Rem is doing, with
  **Stop**, **Pause**, **Resume**, **Allow** and **Deny**, and Esc twice
  stops Rem too. Only one thread uses the computer at a time. Rem's own
  tasks, self-work, reviews and work sent from another desktop never get
  **Computer**. Raticode saves no screenshots; its local action log records
  actions and decisions without typed text or control labels.
- RT Computer Use: Rem reads the controls of the focused window as text, such
  as a checked **Double sided** box and the **Print** button in a print
  dialog, so a model that can't see images can still work. Rem gets a
  screenshot only for graphics or when the text isn't enough, and an
  unchanged screen sends no new image. Password controls and field values
  are left out.
- RT Computer Use: Rem can take a full-resolution close-up of a small part of
  the screen or of the focused window, and click, right-click, double-click,
  middle-click, hover, scroll, point and drag inside it. It can wait for a
  close-up to change, for a window title, or for a dialog to take focus, and
  can check window titles after actions without a screenshot.
- RT Computer Use: Rem can triple-click, press a key up to 50 times or hold
  it for up to 5 seconds, drag with the right or middle button, draw a
  continuous stroke through up to 32 points, and press F13 to F24. Keys and
  mouse buttons always come up on **Stop**, **Pause**, a focus change, a
  failure or the end of the turn.
- RT Computer Use in games: Rem can turn a game's camera and look around while
  holding keys, on X11, XWayland and KDE Plasma. Between Rem's decisions,
  held controls keep walking and turning, stop at walls and keep a target
  centred on their own, and Rem gets small frames of what happened while it
  was thinking. After a failed or refused action, Rem tries another way
  before giving up.
- RT Computer Use: each window gets its own handle, so Rem can tell apart
  several windows of the same app and knows which one just opened. On KDE,
  Rem can put a window on half of its monitor or maximize it, such as two
  pages side by side, and sees an app's own menus and panels, such as
  Firefox's downloads panel.
- RT Computer Use opens installed apps, using a window that is already open
  when there is one. It waits for a slow app, such as a Steam update, for up
  to 10 minutes, with the time waited and any progress on the bar, and stops
  waiting once the app's window stops changing.
- RT Computer Use: Rem can point at a control without clicking, point at two
  controls together, and point at a control while it asks you a question.
  The mark stays until you answer.
- RT Computer Use live voice: talk to Rem while it works, from a thread or
  from Rem's chat, with the sound wave beside **Attach files** or
  **Ctrl+Alt+U** (change it under **Settings > Keybindings**). Raticode's
  offline speech model turns your words into text on this computer. Words
  such as "wait" or "actually" hold Rem's input as soon as they're heard.
  Your first words are kept, even right after you click, and a TV or people
  talking nearby don't keep a phrase open. The speech model stays loaded
  while RT Computer Use is on, so the microphone starts at once; this uses
  about 1 GB of memory.
- RT Computer Use: mute live voice without ending it, with the microphone
  button on the bar, **M** in Raticode's window or by saying "mute". Saying
  "unmute" turns it back on, and one phrase such as "unmute and play some
  music, then mute" works in the order you said it. A muted session doesn't
  time out.
- RT Computer Use: a microphone that disconnects or stops sending sound no
  longer ends live voice or Rem's turn. Raticode looks for it every 2
  seconds and opens it again once it's back, and the bar says *Mic ·
  Disconnected* or *Mic · No sound* until it is. After a KVM switch or an
  unplug, the wake word's microphone comes back by itself and stays chosen
  in **Settings > Devices**.
- RT Computer Use: a **Wake word** under **Settings > Developer > Feature
  Preview > RT Computer Use** (off by default) starts live voice when you
  say it, *computer* or a word you choose, with your request in the same
  breath. Raticode keeps the last 10 seconds of sound in memory only and
  checks them with the offline speech model on this computer; nothing is
  written to disk or sent to a provider. The toolbar shows when it's
  listening, or why it's paused.
- RT Computer Use from your phone: a card at the top of the phone's pages
  shows what Rem is doing, with **Allow**, **Deny**, **Resume** and
  **Stop**. With Raticode Mobile 0.42.0, **Talk to Rem** makes the phone's
  microphone the live voice microphone, the card shows the instruction
  queue with **Clear queue** and Rem's reply, it can listen for the wake
  word, and **Show screen** shows a still picture of the computer's screen
  with restricted apps blacked out. Each phrase heard from the phone passes
  the phone guard before Rem sees it, and a locked phone gets nothing more.
- RT Computer Use: the **RT Computer Use** row in **Settings > Rem > Models
  and accounts** sets the provider, model and effort of new live voice
  threads, or **Same as tasks and threads**.
- RT Computer Use: **Remember KDE access** under **Settings > Developer >
  Feature Preview > RT Computer Use** (off by default) lets KDE Plasma
  remember your approval of screen, keyboard and mouse access, so later
  turns and restarts don't ask again. Each turn still needs **Computer**,
  and turning the setting off forgets the approval.
- RT Computer Use: the bar shows Rem's reply formatted as in chat, with
  headings, lists, code and tables. Links open in Raticode's Browser, an
  image loads only after you click **Show image**, and YouTube links get a
  video card.
- RT Computer Use: only your own message, typed or on your phone, can hand
  work to RT Computer Use; workflows and queued work can't. Rem says it sent
  work to RT Computer Use only once its thread has started, and otherwise
  says why it couldn't.
- RT Computer Use: Rem keeps the newest instruction it hands over as RT
  Computer Use's goal, in its own database, and sends it back to work until
  the goal is done, across restarts and days, typed or said aloud. Running
  out of usage, a failed turn or an unanswered question waits and tries
  again. Only your Stop or Pause, your action limit, a step only you can
  take, or the goal being done ends it, and Rem's chat says how it went.
- Rem tasks: new instructions you send while Raticode runs a task's project
  check start the task's next turn instead of cancelling it.
- RT Computer Use: a **Pause** button on the bar, and saying "pause" in live
  voice, pause Rem. Say "continue" or choose **Resume** to give control back.
- RT Computer Use: live voice started from Rem's chat, the wake word or your
  phone talks to Rem. Each phrase goes to Rem's chat, which answers quick
  questions, puts anything to do on your computer in RT Computer Use's queue
  (at the end, first or in place of the rest) and starts a task for other
  work, so Rem remembers what you asked. Rem's reply shows on the bar.
  Stop, hold words and spoken answers to the bar still act at once.
- RT Computer Use: Rem's chat shows what Rem understood you said aloud, not
  the raw transcription. Misheard words are corrected when the conversation
  makes your meaning plain, so "sky rims" in a game request shows as Skyrim.
  Words Rem can't be sure of stay as heard, and hovering **Said aloud** shows
  what speech recognition heard.
- RT Computer Use: when you talk to Rem, or ask Rem's chat to use RT Computer
  Use with live voice off, Rem answers RT Computer Use's questions from what
  you said, so it stops for you only when nothing you said settles them. A
  note under the question on the bar and phone says Rem is checking, or why
  the question is yours. Rem never answers permission requests or warnings.
  A question, choice or answer about sending, paying, buying, deleting,
  sharing, signing in, a password or submitting a form always waits for you:
  Raticode checks the words itself, not only Rem's instructions.
- RT Computer Use: Rem's chat doesn't see the words RT Computer Use wrote
  about your screen (its replies, the bar's status line and a question's
  text), only its queue and whether something waits on you, so a web page
  can't steer what Rem hands to your screen or starts. The one exception is
  RT Computer Use's last reply while its goal waits on you, which Rem reads
  to tell you what's needed; those words never start, change or send
  anything on their own.
- RT Computer Use's held controls check each key combination they could have
  down on its own, so one extra key no longer hides Ctrl+V, Ctrl+M, a
  browser's developer-tools keys or Ctrl+H in a Save dialog, and they check
  focus and the pointer right before each key or button goes down, so a
  click can't land on Raticode's own bar or a key in a window that just
  took focus.
- RT Computer Use: Rem can draw on your screen to show you things without
  clicking: arrows, highlight boxes, circles, a spotlight, numbered steps and
  callouts, over any app. You can click through them, **Stop** stays on top,
  and they fade after 20 seconds by default, when Rem sends input, or shortly
  after its turn ends.
- RT Computer Use: **Stop listening after silence** under **Settings >
  Developer > Feature Preview > RT Computer Use** sets how long live voice
  keeps the microphone on while you're quiet: 1, 3, 5 or 15 minutes, or never.
  The default is 15 minutes; before, it was always 45 seconds.
- RT Computer Use: Rem finishes a save in a KDE Save dialog that belongs to
  the app it uses, such as Firefox's **Save Image As…**, instead of leaving
  the save to you. Only Save and Open dialogs: a screen sharing, remote
  control or app chooser dialog stays yours to answer.
- File explorer: **Open in terminal** on a folder, the project root or a file
  starts a new terminal in that folder, or in the file's folder, in the bottom
  panel or the **Terminal** editor tab, wherever **Settings > Layout > Terminal
  location** puts terminals.
- Terminal: tabs come back with their names, groups and last folder after
  you restart Raticode, reload the window or change **Settings > Layout >
  Terminal location**. Each gets a new shell under a *Restored · new shell
  in …* line; output isn't kept.
- Terminal: when a shell exits or fails to start, the tab shows the exit code
  or the reason. Press Enter or choose **Restart terminal** to start a new
  shell in the same tab, with its old output kept above a line.
- Terminal: closing a terminal, its group or the **Terminal** tab, quitting
  Raticode, changing the terminal location or **Reset layout** first asks
  you when a program is still running in a terminal, and names that program.
- Code editor: Mod+Shift+T, or **Reopen closed tab** in the tab menu,
  reopens the file or workflow tab you closed last, at its cursor and scroll
  position, up to 25 tabs back. Tabs closed with **Close all** and the other
  close commands come back too, and a file deleted since is skipped with a
  notice. With Browser showing, Mod+Shift+T still reopens web tabs.
- Search: each match in Search results has **Replace this match** and
  **Dismiss**, and each file has **Dismiss file**; **Replace all** and
  **Replace in file** skip what you dismissed. Up and Down in the search box
  bring back your last 20 searches with their options, F4 and Shift+F4 open
  the next and previous result, and the results list is one Tab stop that the
  arrow keys move through.
- Board: select several tickets with Ctrl or Cmd-click, Shift-click, X or
  Mod+A, then move, cancel, approve, decline, reprioritize or reassign them
  from the bar under the board. Dragging a selected ticket moves them all,
  and Escape clears the selection. Tickets an action can't change are
  skipped and named in one notice, and one **Undo** reverses the moves.
- Board: **Proposed (n)**, between **Board** and **People**, lists Rem's
  open proposals, newest first, with why Rem suggests each one and its
  **Done when**. Each row has **Approve**, **Decline** (with an optional
  reason) and **Open**. **Might duplicate REM-n** names a ticket the
  proposal may repeat.
- Board: arrow keys move between tickets. Home and End go to a column's
  first and last ticket, and Ctrl+Home and Ctrl+End to the board's. The
  board is one Tab stop, so Tab leaves it from the ticket you focused last.
- Tickets: comments and status notes in a ticket's history show formatted as
  Markdown, on the desktop and the phone.
- Rem's chat shows a conversation's newest 5 replies, with **View N older
  replies** above them. Clicking a conversation's first message or **Open
  conversation** opens the whole conversation in the chat's place, with its
  own message box and a back arrow.
- Rem's chat: search finds older conversations by name, on the desktop and
  the phone, within the **Mine** and Rem filters.
- Rems: **Send to…** beside an auto-routed message hands it to another Rem,
  on the desktop, the phone and with `Raticode rem send-to`. When Rem
  couldn't decide who should answer, the note says so and names the first
  Rem with the project, which got the message.
- Rems: removing a Rem says how many of its open tickets and objectives go
  back to Rem and what is deleted for good, and its tasks and objectives move
  to Rem too. Under a Rem's **What it's for**, a line says which Rem gets the
  tickets it files, as Raticode reads the text.
- Rems: an added Rem's picture is built from a face (Cheerful, Sleepy or
  Curious), ears (Round, Pointed or Folded), a fur colour and a background
  colour, on the desktop and the phone. The editor shows a large and a
  chat-size preview, offers three starting pictures (Sunny, Scout and Dusk)
  or another Rem's picture, and names a Rem that already uses the same one.
  **Shuffle** changes one choice or every choice you haven't locked, picks a
  picture no Rem uses yet, and can be undone, and an added Rem can go back to
  its previous picture. A new Rem starts with a random, little-used colour.
  A phone paired with an older computer keeps the eight colours, and a
  picture edited while the phone is disconnected waits until the computer
  can take it.
- Fallback providers: each Rem can list up to 5 fallback providers in its
  settings, each showing whether it is ready and with a model picked from the
  provider's list; signed-out providers, the Rem's own work model and
  duplicates aren't offered. When the Rem's own provider's sign-in runs out,
  the provider is down or it isn't installed, the Rem runs the failed task
  again on the first usable fallback for 4 hours. A banner above the chat
  shows this, with **Stop using fallback model**. With no fallback left, only
  that Rem's self-work stops; the banner says when it tries again and offers
  **Try again now** and **Set fallback providers**. The phone shows the
  banners and edits the list, and `rem rems edit --fallbacks` sets it too.
- Models: choose **Fast** or **Ultrafast** under **Speed** for a model whose
  provider offers it, in **Settings > Rem > Models and accounts**, a
  thread's model menu, a Rem's own choices, fallback providers and other
  model menus, on the desktop and the phone. Codex, Claude Code, Cursor and
  the OpenAI and Anthropic API profiles support it, and a workflow names it
  as `model@fast` or `model@ultrafast`. **Provider default** removes the
  speed request. Faster speeds can use more of your allowance or cost
  extra.
- Rem tasks wait for a provider sign-in instead of failing. A task whose
  sign-in ran out shows "Waiting for you to sign in to <provider> again", Rem
  posts one chat message pointing to **Settings > Providers**, and self-work
  holds new work until the sign-in works. A ticket blocked only by a sign-in
  starts again once it works, without using up Auto mode's tries. When the
  sign-in check says signed in but the provider keeps refusing, the task
  stops after 3 tries.
- Rem tasks: a task's editor has a Rem menu that gives its next runs to
  another Rem (also `rem tasks edit --rem`), and Source Control's History
  names the Rem that made each of a task's commits, on the desktop and the
  phone.
- Rem tasks: **Repeat** takes minutes or hours, on the desktop and the phone.
- Rem tasks: **Done** lists tasks finished in the last 7 days, 50 at a
  time. Older tasks, and ones you archive with **Archive all** on **Done** or
  **Archive** in a task's menu, move to a new **Archived tasks** section
  that loads only when opened. **Move back to Done** and **Undo** reverse
  it, and nothing is deleted. The phone leaves archived tasks out. The CLI
  has `Raticode rem tasks archive`, `unarchive` and `list --archived`.
- Self-work: before each research round, self-work follows up on its Rem's
  own tasks blocked in the last 24 hours, in each task's thread, asking the
  worker to fix the blocker and land the work. It skips tasks you stopped,
  paused or deleted, questions waiting for you and blocks only you can
  clear, such as a sign-in or a provider outage, and tries each task at most
  twice, 6 hours apart. The chat and the self-work report say what was
  retried and why. **Retry blocked tasks** in each Rem's self-work settings,
  on by default, turns this and self-work's other unblocking on or off. It
  can also be set from the phone and with `Raticode selfwork set
  --retry-blocked` or `Raticode rem rems edit --retry-blocked`.
- Self-work report: each row names its outcome in words, such as Done,
  Researched or Needs you, next to its icon, and opens its ticket. **While
  you were away** names up to five tickets that need you. Rem's settings open
  the last self-work report in the chat, on the desktop and the phone.
- Worktree setup: **Review setup** shows what changed since the version you
  approved, as a diff above **Approve this setup**.
- Getting started: when no coding app is ready, Rem's welcome says so and
  opens **Settings > Providers** at **Not installed**. Each row there names
  the command Raticode looks for, such as `claude`, and links to that app's
  setup guide. When Rem's app isn't installed or is turned off, the welcome
  offers a one-click **Use** button for the first app that is ready and
  signed in.
- Posts: the Posts button in the sidebar shows how many posts need you
  (waiting for approval, due now or in Problems). A desktop notice and a
  phone alert say when a LinkedIn post is due or a post runs into a problem,
  without the post's text, and clicking either opens Posts.
- Workflow runs: under **Pause all triggers**, a list names each trigger that
  is on but not starting (a changed or unapproved workflow, the daily limit
  or a **Can't start** entry), with **Open** to go to it. The header says
  whether triggers run in Raticode, the background scheduler or not at all,
  and a **Start at login** switch sits next to **Pause all triggers**.
- Triggers: a desktop notice, and a line in Rem's **While you were away**
  card, say when a trigger stops starting because it waits for approval or
  reached its daily limit. Clicking the notice opens the workflow's triggers,
  with **Review changes** open when approval is needed.
- Workflow tests: **Add to tests** in a finished run's menu opens the
  **Tests** panel with a new test case made from that run's inputs, trigger
  events and outcome. Password inputs are left out and named so you can fill
  them in. Nothing is saved until **Save case**.
- Workflow tests: the test case form shows one field per input the workflow
  declares, like the **Run** dialog, instead of a JSON box. Inputs the
  workflow doesn't declare stay in an **Other inputs (JSON)** box. **Looks
  at** suggests the workflow's status, error, outputs and steps, and a judge
  check picks its provider and model from lists.
- The **Import workflow** dialog lists what a bundle runs before you import
  it: commands, apps it starts, web addresses it fetches or opens, agent and
  Rem steps, MCP servers, child workflows and notifications that leave the
  computer, with the host or recipients. A bundle that doesn't compile shows
  why.
- Approvals: a waiting approval shows a "Then:" line under each answer, and
  one for the timeout, naming the steps that answer starts, on the computer
  and the phone.
- Workflows: the checker warns when a route from an approval gate would also
  run after a rejection. The first edge you draw from a gate is saved as
  "when approved" and the second as "otherwise".
- (phone) Before pairing, the phone app keeps its bottom bar. The browser,
  voice commands, a board kept only on the phone (encrypted, and copied to
  the computer's board once paired) and **This phone** folders in Files all
  work. Pages that need the computer say why.
- (phone) Screens show what the computer last sent as soon as the app
  starts, with a line saying when it came. Rem's chat sends while the phone
  reconnects: messages wait as "Queued on phone" and go out on reconnect.
- (phone) An opened conversation thread has its own message box that writes
  in the thread.
- (phone) A Rem task's page has **Edit**, and the **New task** form has a
  **Done when** list. Self-work settings get **End now** and **Cancel** on
  timed windows, and rows for tokens per session, tokens per day and rate
  limit use.
- Sign-in end warnings: when Claude Code's default sign-in or a Claude Code
  account's sign-in ends within 3 days, its row in **Settings > Providers**
  shows "Sign-in ends" with the date next to a **Sign in** button, and Rem
  posts one chat message per sign-in, so you can renew it before overnight
  self-work fails on it.
- Emulator lane: a develop or maintain worker or reviewer whose sandbox can't
  start an Android emulator names the phone test, and Raticode runs it on a
  private headless emulator with only `/dev/kvm` and no network, then returns
  pass or fail and the test's screenshots to the turn and the reviewer.
- Thread tools: **Show tools** (the wrench) on an MCP server from Raticode's
  list starts the server and lists its tools with their arguments, or shows why
  it didn't start, with **Try again**.
- Thread tools: removing a shared MCP server or an added skill asks first and
  says what it changes for every thread. A Claude Code turn's trace says when
  an MCP server it was given didn't connect or needs a sign-in.
- Thread tools: an MCP server can take a header or variable value from a
  saved workflow secret, under **Keys from workflow secrets** or with
  `Raticode rem mcp add --secret-header` and `--secret-env`. The value is
  read only when a turn starts, never shows on a command line, is deleted
  with the provider's files when the turn ends and shows as `[REDACTED]` in
  the thread. A server on another computer needs an `https://` address to
  get a key. When a turn leaves a server out, its trace says why in an **MCP
  server left out** entry.
- Thread tools and `Raticode rem mcp add` warn when an MCP server's address
  or arguments hold a key, such as a password in the URL or a value after a
  key-named flag, and point to **Keys from workflow secrets**.
- Thread tools: each row of an MCP server's **Keys from workflow secrets**
  shows whether its secret is **Saved**, in the **Secrets folder**, **From
  environment** or **Missing**, and a missing one has **Save value** to save it
  right there. A server whose secret is missing says so on its row, because Rem
  threads leave it out.
- Settings: a **Secrets** category lists every saved workflow secret with
  **Replace**, **Remove** and **Add secret**, so managing one no longer needs a
  workflow open. Search finds it under secret, key, API key, token and
  keychain. The workflow inspector keeps its own **Secrets** section.

### Changed

- RT Computer Use doesn't pause when the mouse moves, whether you move it
  or a game or the desktop does. Pause it with **Pause** or by saying "pause".
  Rem still won't click where you moved the pointer: that click is skipped
  and Rem is told why, without pausing.
- RT Computer Use live voice keeps an instruction queue that a quick call to the
  thread's provider rewrites after each phrase: it can merge, reword, reorder or
  remove instructions, so *"Actually, go to YouTube Music first"* goes ahead of
  the rest. Rem works through the queue one instruction at a time in one turn,
  is woken by new instructions, and stops and changes course when you change
  the one it's working on. Click **Queue** on the bar to see the list.
- RT Computer Use: with **Computer** on, a web request opens in your own
  browser window on screen, usually your open Firefox, even when you don't
  name a browser. Rem uses **Browser** only when you ask for Rem's Browser,
  an isolated, private or background tab or a separate profile, or rule out
  your desktop.
- RT Computer Use: a reply or error on the desktop bar stays until a newer
  one replaces it, with a small **×** to dismiss it, instead of disappearing
  after 10 seconds.
- RT Computer Use sessions have no fixed action count. To cap a
  session, turn on **Action limit** under **Settings > Developer > Feature
  Preview > RT Computer Use** and choose how many actions it allows.
- Rem's review: after the first round, a review sends the work back only for a
  finding left unfixed, a regression, a problem the repair introduced (including
  a security problem in the task's code), a failed criterion or a failed check. A
  new edge case it finds then is kept as a follow-up note instead of using up
  the task's repairs.
- Rem's review never asks the worker for evidence its sandbox can't produce,
  such as a screenshot the sandbox blocks or one that needs Browser while it's
  off. The reviewer's own capture limits no longer go back as problems, and a
  worker that can't take screenshots says `No screenshots:` with the reason.
- Self-work no longer fills **Conversations** with one thread per task. Every
  task self-work starts toward an objective goes in that objective's one
  conversation thread, named after it, and self-work toward no objective goes in
  one **Other self-work** thread per Rem, on the desktop and the phone. Threads
  self-work started before stay as they are.
- In Rem's chat, the first message of each self-work thread has a line above it
  naming what the thread serves, such as *Self-work · Improve UX quality across
  Raticode*, using the thread's name in **Conversations**. Clicking or tapping it
  opens the conversation, on the desktop and the phone.
- In Rem's chat, **Show previews**, **4 more files**, **3 replies** and **Open
  conversation** under a conversation's first message now sit together in one
  short row lined up with its files, in place of three spread-out lines.
- Rem's chat: a conversation's first message lists its 3 most recently
  active tasks as one-line cards and its files as small chips. **N more**
  opens the conversation, and **Show previews** shows full tiles.
  Conversations open at the newest message, on the desktop and the phone.
- Settings, Source Control, workflows, Usage, ticket history, Kanban, the chat
  model picker and Rem's chat open on what they showed last time while they
  check for changes, instead of a blank or loading screen. Commit frees its
  buttons at once, and a backend restart keeps the window open and shows each
  step.
- **Settings > Usage** opens in a fraction of a second, and each part loads
  on its own. Changing the period no longer asks every provider again.
- Rem prepares chat replies in seconds instead of minutes when it has a long
  history of runs. A Claude Code reply that goes silent for 30 seconds is
  asked again.
- Search in a git project asks git which files hold the text before reading
  any, so plain-text searches finish sooner, and a new search stops the one
  before it.
- If the backend stops by itself, Raticode starts it again behind the open
  window, up to 3 times in 10 minutes, and says why. If the backend doesn't
  start at launch, the open window shows the error with **Try again** and
  **Open logs**. A separate error window opens only when no Raticode window
  is on screen.
- **Forget** on a memory in **What Rem remembers** (desktop and phone),
  **Remove key** for Jev and **Remove** on a local model server now ask first
  and say what stops working. **Keep as is** leaves them as they were.
- Settings: Escape first cancels the edit in the focused field, and a second
  Escape closes Settings. A number field left blank keeps the saved limit
  instead of saving 0.
- Keyboard shortcuts that start with the same key, such as two that begin
  with Ctrl+K, both work: Raticode waits for the second key, in the desktop
  app and in Browser tabs.
- Rem: changing Rem's provider resets its default model and effort to
  **Automatic**.
- Settings > Providers names Grok "Grok" instead of "xAI Grok". Searching
  Settings for "xAI" still finds it.
- Chat attachments: attached HTML is read the way Read web page reads a page,
  keeping table header rows, image alt text, links and formatting as
  Markdown.
- Self-work's next start follows only the share of usage used now, so a
  reading of 85% no longer waits for the weekly reset. Only reaching the aim
  waits for it.
- Self-work's unblocking of tickets leaves alone a ticket whose run was
  blocked more than 24 hours ago.
- Workflows: a route on a step's own failed status, such as `== "failure"`,
  now needs `allow-fail: true`, as **when failed** already did.
- Workflow editor: the path picker's **Gofer data** button is now **Data
  folder**, and the node inspector's **Execution** section is **How it
  runs**.
- The OpenAI API provider's default model moves from gpt-5-mini, which OpenAI
  retired on 11 December, to gpt-6.1-terra.
- (phone) Web pictures in Rem's replies load on the phone only where they
  load on the desktop: at once after web tools, behind a **Show image** tap
  elsewhere, and never in ticket text.

### Fixed

- RT Computer Use can open a local document you ask for, such as a report Rem
  saved, in your own browser: it may type a `file:` address that names one web
  page, PDF, text or picture file by its full path. Folders, hidden files and
  folders such as `.ssh`, and other browser-internal addresses stay refused.
- RT Computer Use: when it stops on a step only you can take, ask Rem what it
  needs. Rem now reads RT Computer Use's last reply on its goal and tells you,
  instead of saying it can't see the thread. Those words never start, change
  or send anything on their own.
- RT Computer Use: everything you say to Rem in one live voice session goes in
  one conversation in Rem's chat and the Rem plugin, instead of a new
  conversation for every phrase.
- RT Computer Use: on XWayland, Rem doesn't pause with "You have control"
  when you haven't touched the mouse. A new session trusts the input devices
  from its start once Rem's input has shown up as its own, and a game holding
  the pointer away from a close-up click stops that click instead of pausing
  Rem. **Pause**, **Stop** and Esc twice still take over at once.
- RT Computer Use doesn't ask permission for what you already asked, such as
  *"May I continue selecting a city on the map?"* after *"go to any city"*.
  When you pause Rem, its next action waits for you to give control back
  instead of asking, then Rem looks again and carries on. A turn that ends while you have control keeps its
  instruction queued.
- RT Computer Use live voice understands spoken answers while Rem waits on
  you: *"Continue"*, *"Resume"*, *"Go ahead"* or *"Yes"* gives control back or
  answers Continue or Allow, *"No"* answers Stop or Deny, and a choice's name
  picks it. Before, only *"Stop"* worked by voice and the rest was dropped.
  Allowing a warning still needs a click.
- RT Computer Use live voice has no time limit. It runs until you stop it or
  the quiet timeout ends it, instead of ending after 30 minutes with "Live
  voice reached its time limit."
- RT Computer Use: when background live voice stops with a message, its notice
  offers **Continue** instead of **Try again**, in the same thread, with the
  instructions Rem hadn't finished back in the queue.
- RT Computer Use: saying *"Stop it"*, *"Stop now"*, *"Stop, please"* or *"Stop,
  Rem"* ends live voice, Rem's turn and the queue, like **Stop** on the bar.
  Before, only *"Stop"* or *"Cancel"* on its own did, and the other words went
  to the queue, so Rem often kept working or went on to the next instruction.
  Words with *"stop"* whose queue update fails now stop too, instead of
  joining the queue as an instruction.
- RT Computer Use on KDE can move a native window by its title bar or
  resize it from an edge, larger or smaller, with a drag that may end anywhere
  on the shared monitor: the window moving under Rem's own drag no longer
  stops Rem with "KDE could no longer verify the selected window".
- RT Computer Use can click in a native KDE Wayland app window that KWin placed
  at a part-pixel position, such as an unmaximized Discord window. Before, the
  pointer reached the button but every click was refused with "KDE could no
  longer verify the selected window", so Rem couldn't close a Discord pop-up.
- The website builds again: the workflow sharing page's `{{...}}` placeholder broke the
  whole VitePress build from 14 December, and five workflow placeholders such as
  `{{name}}` on the agent, prompt file, Rem prompt, MCP tool and inputs pages showed as
  empty code. The landing check now fails on a placeholder Vue would read.
- Unattended turns read files in your other projects and your Documents,
  Downloads and Desktop folders that only look like keys: certificate-only
  `.pem` and `.csr` files, `.env.tpl` and `.env.tmpl` templates and Keynote
  decks (`.key`). A `.pem` with a private key in it stays hidden. Rem's file
  guard and the phone's Files no longer lock `.env.example` and other `.env`
  templates, public SSH keys (`.pub`) or certificate-only `.pem` files, and a
  phone asking for a public certificate isn't locked.
- The first unattended turn after the backend starts no longer pays for a fresh
  search for browser profiles: the backend runs it once at start.
- Moving a folder to another drive keeps the original when a file inside it
  changes while the copy is put in place. Before, that edit was deleted with the
  original and the copy held the older file.
- Rem: a task whose review still found problems after the worker's two repairs
  now stays blocked with those findings. It no longer counts as an interrupted
  review, so **Retry review** and self-work don't check the same work again
  with two fresh repairs (auto mode did that up to three times). Retrying a
  review that really was cut short keeps the repairs the run already used.
- (phone) A phone no longer reconnects every few seconds after a dropped
  connection while the computer is awake. It resent a sync request queued before
  the drop, the computer replayed everything after that request's old cursor, and
  the phone ended the connection on the first old answer it could no longer place.
  The computer now answers such a request instead of replaying from it, which
  frees a phone already stuck this way without reinstalling. An updated phone
  sends a fresh sync request on every connection and passes over an event it
  can't apply, with a line in the Developer log, instead of reconnecting for it.
- (phone) *Can't reach your desktop. It may be asleep.* and **Wake computer** now
  appear only when nothing answered at the computer's address. When the computer
  answered and the connection failed afterwards, the status says so.
- A follow-up sent while a task works no longer blocks the task with *Work
  stopped* now and then. Raticode's check of which workers to stop could read the
  run just before the worker took the follow-up, and then stop the turn that
  follow-up had just started.
- Usage no longer counts a Codex thread's earlier turns again with each later
  turn. Codex reports a resumed turn's usage as the whole thread's total so far,
  and Raticode now records only what that turn added, so Codex tokens, the API
  cost estimate and task and ticket totals read true. Codex reasoning tokens are
  recorded too, and **Settings > Usage** shows them under each provider's
  output.
- Codex calls recorded before that fix are corrected too, once, the first time
  Raticode opens its usage records after updating: each resumed Codex turn
  keeps only what it added, so the daily tokens chart, task and ticket totals
  and the cost estimate for earlier days read true. On one day of a Codex
  Rem's task work this took the Codex bar from 2.6 billion tokens to 0.93
  billion.
- Rem: with **Remove Co-authored-by lines** on, a `Co-Authored-By: Claude`
  line no longer gets through. Claude Code turns start with Claude Code's own
  attribution setting off, so it stops telling its model to add the line.
  Rem removes the line from every commit of a worker's branch before landing
  it, including commits made with `commit-tree`, `cherry-pick` or
  `--no-verify`, which skip the commit check. A push from Rem, a worker or a
  workflow step stops when it would send a commit that still has the line.
- Codex runs start again on Codex 0.177, which refused every run over a
  renamed image setting. Raticode now leaves out settings the installed Codex
  doesn't know, in commit messages too. Follow-ups and retries work again on
  a task whose first turn failed before its provider started.
- Codex task workers can commit their work for review while the shared git
  folder stays read-only. A commit that can't be saved stops the run and
  names the commit instead of being lost, and split-index worktrees work.
- A project's malformed or unusual `.codex/config.toml` no longer stops a
  Codex turn from setting up its tool servers.
- A Claude Code turn that has answered ends within a minute, even when a
  background command it started is still running.
- Unattended Claude Code turns can read the long command outputs Claude Code
  saves for them.
- Claude Code's sign-in status no longer fails on a sign-in end date with no
  time zone, and Raticode finds a Claude Code CLI installed outside `PATH`.
- Rem's reply keeps growing in the chat while it's written, instead of
  stalling half finished until the whole answer arrives.
- Cancelling a second reply before it starts stops only that reply, not the
  first.
- Saving a report again at the same path replaces the earlier save instead of
  blocking the task.
- A worker's or reviewer's screenshots are no longer deleted when its turn
  also got a background file, which sent passing work back again and again.
  The screenshot review counts a look only when a tool really showed the
  reviewer an image.
- Rem's review: a screenshot that a worker you watch saved in Raticode's data
  folder and linked now counts. Raticode copies it into the run's evidence
  folder before the review. Before, the work went back saying nothing was
  linked until the task stopped. Every worker is told to save evidence in
  that folder, and twice per run such a send-back doesn't use up a repair.
- Rem no longer drops an open project that sits inside another folder
  Raticode was given earlier, with "Bundle path is outside the approved
  Raticode desktop roots".
- Rem's change summary shows again for turns in a project with a large
  git-ignored folder, such as build output. Folders git ignores as a whole
  are no longer copied for the summary and its undo. Ignored files
  elsewhere, such as a `.env` at the project root, still are.
- Rem tasks: editing a task on the desktop saves only the fields you changed,
  so it no longer overwrites newer instructions or changes the task's Rem. A
  field changed elsewhere asks which version to keep. Unfinished edits and a
  **Start after** prerequisite survive refreshes and schedule switches, and a
  **Done when** check still in the box is saved with the task.
- (phone) A task with a **Done when** check of 600 characters or more keeps
  its checks unchanged when you edit it on the phone. Daily and weekly tasks
  show which time zone they run in.
- Self-work files its proposals when research succeeds on a retry, and
  research retried after its Rem was removed files them for the default Rem
  instead of losing them.
- Self-work: the away summary counts only work that still needs you, by each
  ticket's latest outcome. A report of more than 30 tasks lists failed and
  blocked tasks first and says how many it left out.
- Self-work reports: the per-Rem numbers count first-time review passes
  separately for each Rem. Asking Rem for a report again, or for an older
  one, shows the figures and tasks the report had when it was made.
- Self-work settings: an edit of **When to stop** from an older view no
  longer overwrites a newer saved value. A self-work limit or **Limit
  alerts** value outside the allowed range is refused with the range, and the
  saved values stay. On the phone, a refused **Clear** stays on screen with
  its reason.
- Rem's memories: an edit or **Forget** sent from an older view no longer
  overwrites a newer change. Undo restores a memory that one reply changed
  several times. Two projects can remember the same instruction. End dates
  follow the computer's calendar and time zone when the phone travels, and
  the phone shows and copies every saved memory, not only the first 500.
- Rem's chat: **Mark all read** and opening a conversation mark only the
  replies you have seen. A reply that arrives during the request, or one
  that hasn't loaded yet, stays unread, on the desktop and the phone. If
  messages fail to load, the chat offers **Retry**.
- Rem's chat: search opens a match that the Rem filter hides, showing
  everyone with a way back to the selected Rem. A jump to an older match is
  no longer lost while earlier messages load, on the desktop and the phone.
- Rem's chat: renaming a conversation on the desktop and the phone at the
  same time keeps your draft and shows the saved name instead of one
  silently replacing the other. The name field keeps focus while the list
  updates, and on the phone a rename made while disconnected waits with
  **Save** off until it reconnects.
- Rem's chat: **Conversations** shows files and attachments under their
  messages, even with no text. A picture made again at the same path shows a
  preview in a new reply. Search leaves out replaced requests.
- Rem's chat: when editing a message fails, the original message stays
  selected with its notice and your revised text is kept. An edit or **Take
  back** that arrives after another device already changed or took back the
  same message is refused with an explanation, on the desktop and the phone,
  and your unsent edit stays.
- (phone) Earlier replies load in the open conversation, the newest reply
  stays last, and the search and the selected name come back after you open
  a task. Each message Rem's chat refuses stays in the order you sent it,
  with its own reason, **Try again** and **Edit**.
- Rems: when the desktop and the phone edit an added Rem's name or
  instructions at the same time, you see both versions and choose which to
  keep. A draft stays until its save succeeds, and a refused save says why.
  Saving a name typed as `@Finn` shows Finn.
- Settings search shows the matching controls themselves, including custom
  sections such as Memory, paired devices, Tailscale setup and provider
  sign-in and usage rows. Searching for fallback providers or the allowance
  points to each Rem's settings, and a search with no match says so.
- Settings shows a warning with **Retry** when a change couldn't be saved,
  instead of looking saved.
- Settings > Providers: a slow account check no longer reverses a sign-in
  that just finished, and two thread accounts signing in at once both show
  their result. Account lists load up to three accounts at a time and offer
  **Retry** when a read fails. A rejected executable path puts the saved one
  back. Ready providers and models stay selectable while Rem checks other
  apps. Usage tokens update again after a provider sign-in or change.
- Settings: **Tidy voice messages** keeps the provider you chose while its
  models load, with **Retry** if they fail. Commit settings show **Retry**
  instead of editable controls when they fail to load. The saved order and
  placement of computers no longer jump back when an older refresh finishes.
- Secrets: **Add secret** no longer replaces a secret already saved under
  that name; it points to **Replace**. Adding a local model server whose key
  name is already saved asks whether to reuse or replace the key, and the
  server is checked with the key actually in the keychain.
- Pairing: an invitation link that has expired, or comes from a computer
  whose clock runs over 5 minutes ahead, says so and suggests making a new
  link and turning on automatic date and time, instead of a general refusal.
  Each invitation shows only for the kind of device it was made for.
- Dictation: **Hold to talk** works with a two-key shortcut, and the
  microphone closes as soon as you let go or the window loses focus, even
  while dictation is still starting.
- Browser tabs no longer catch the workflow graph's and code editor's
  shortcuts, so keys typed in a page reach the page.
- Browser: the address field searches typed text that has a colon, such as
  `error: cannot find module react`, instead of refusing it. A link the
  Browser doesn't open, such as `mailto:` or `chrome://settings`, shows why
  under the address bar.
- Browser: Rem's three site lists check every entry before saving any of
  them, mark the entries to fix and keep your draft, instead of losing the
  saved list. A malformed address, or a wildcard in front of a web address,
  is refused, and bracketed IPv6 sites stay after a reload.
- Terminal: when a Git command such as `git commit` opens its editor in
  Raticode and the request drops its connection or sends too much, the
  desktop app no longer crashes with an error dialog.
- Application log: rows you selected in a paused log stay there for **Copy**
  and **Ask Rem** while new entries arrive. The source filter resets when
  its source leaves the log.
- Source Control's history no longer fails the whole graph when a branch is
  deleted while it reads.
- Emulator lane: a project check that starts while a device test is building
  no longer deletes the test's worktree and app mid-build, and a reviewer's
  worktree stays available for the whole review.
- Project checks, emulator lane tests and worktree setup start again on a
  computer where the sandbox hides thousands of folders. Before, they failed
  with "Argument list too long".
- A folder copy or move that Raticode refuses leaves nothing behind at the
  destination.
- A data folder whose path contains `#` or `?` opens the right files.
  Before, Second Brain receipts read nothing or made a stray file.
- The backend no longer hangs on a pipe a worker leaves where project
  instructions or a workflow's cached result should be, and a very long
  worker command no longer stalls the landing check.
- Workflows: the type check reads `true` and `false` schemas properly, so an
  "any value" output no longer passes as an integer. A step name with a
  look-alike letter such as İ or the Kelvin sign, or a template list index
  with a superscript digit, shows a problem instead of crashing the check.
- Start at login on Windows refuses a data folder path that contains `%` and
  names the folder, instead of writing a login script that fails.
- Posts and its need-you count list every open post, however many newer
  posts were published, declined or cancelled. Rem's post list says when
  more posts match. An X account whose sign-in reply has no username is
  named **X** instead of *@None*.
- (phone) Alerts for workflow messages, questions and Posts more than two
  weeks old now show; Android 16 dropped them.
- An HTTPS request whose certificate check fails says so, with the reason,
  instead of blaming the request's headers.

### Security

- RT Computer Use checks each piece of text and each key it sends to a KDE
  Save or Open dialog, in Auto or Manual mode. It refuses text that names a
  hidden file or folder (such as `.ssh`, `.bashrc` or `.config/autostart`) or
  ends in a lone dot, a `$VARIABLE` path, a `file:` address, text with a line
  break in it (pressed as Enter), the period key with any modifier, Shift
  included, and the keys that show hidden files. Before, Rem could save a page
  into your autostart folder or pick your SSH key for a web page's upload
  without a question in Auto mode. The check covers what Rem sends, not the
  finished name: editing keys can still rearrange text already in the field.
- RT Computer Use never holds **Esc** down, alone or in a combination such
  as Esc+Shift, so a held Esc can't switch off the two-press Esc Stop.
- An answer typed on your paired phone to RT Computer Use's question passes
  the phone guard over the phone's fast lane, as it already did over messages.
  Before, a suspicious answer reached Rem and the phone stayed unlocked. A phone
  locked while its **Talk to Rem** tap is in flight no longer becomes the live
  voice microphone, and a phone can have at most four taps waiting at once.
- A worker's screenshot that the review copies from Raticode's data folder is
  now checked again after it is opened, so a folder swapped for a link after
  the checks can't make Raticode copy an image from somewhere else, such as a
  credential folder.
- RT Computer Use never types browser-internal or script addresses
  (`file:`, `about:`, `chrome:`, `view-source:`, `javascript:`, `data:` and the
  like) into a browser, and never presses keys that open a browser's
  developer tools, console or page source, in Auto or Manual mode, so Rem
  can't open `about:logins` or a local SSH key in Firefox, or reach the browser
  console.
- RT Computer Use never opens Python shells, IDEs with a built-in terminal,
  PuTTY, menu editors, dconf Editor or Startup Applications, or any installed
  app whose desktop entry starts a shell or a script interpreter.
- A folder in a project that the sandbox can't read, and an unreadable shared
  `.git/worktrees` folder, are now read-only to the next turn as a whole. Before,
  a turn could take a folder's read permission away so the next turn didn't find
  the nested repository in it, or any linked worktree's admin files, then put the
  permission back and change their git config.
- The desktop app moves to Electron 45.8.2. 45.8.0 backports upstream fixes to
  ANGLE, Chromium, Dawn, PDFium, Skia and V8 and moves to Chromium
  156.0.8078.149 and Node.js 24.24.0; 45.8.1 moves to Chromium 156.0.8078.157;
  45.8.2 moves to Chromium 156.0.8078.159, which fixes 17 security bugs (1
  critical, 13 high).
- `npm audit` in the desktop app's folder is clean again. The build tools move
  to tar 8.1.12, node-gyp 13.2.0 and plist 5.2.2, which fix 22 node-tar
  advisories and plist's binary-parser advisory. node-gyp 13.2 is the first
  release that builds the terminal with tar 8, so the reviewed tar and plist
  exceptions are gone. None of these tools ship inside the app.
- A `.key` file counts as a Keynote deck, readable by sandboxed turns, only when no
  private key appears anywhere in its bytes or in any entry once unpacked. Before,
  only the first 64 KB were searched, so a ZIP holding a compressed key, or a key
  stored further in, counted as a deck.
- RT Computer Use asks before Ctrl+M, Ctrl+J or Linefeed the first time in each app,
  as it does for Enter. Terminals, including ones in a web page, read them as Enter.
- The **Import workflow** dialog lists every path a bundle's steps read,
  write, append to, move, delete, open or run a program in, including prompt
  templates, search and vector index folders, loop sources, agent files and
  working folders, marking a path outside the project, such as `~/.bashrc`, as
  **Outside the project**. Files a command or script opens itself aren't
  listed. It also names the environment variables each command sets and warns
  about ones that change what runs, such as `BASH_ENV` or `PATH`. Before, a bundle that only changed files outside the
  project showed "No commands, web addresses, …".
- A Codex turn leaves out a local MCP server whose key from a workflow secret
  is named like a variable Codex or its commands rely on, such as
  `OPENAI_BASE_URL`, `HTTPS_PROXY`, `SSL_CERT_FILE`, `BASH_ENV` or a `GIT_`
  name. Codex passes those variables in its own environment, so the value would
  have redirected Codex's requests or run with every command it starts. Other
  providers give each server its own variables and keep such a server.
- Sandboxed turns can't read the browser profiles tools keep in your cache and
  data folders, such as chrome-devtools-mcp's and Playwright's MCP server's
  Chromium profiles in `~/.cache`, or the sign-ins of a single Firefox profile
  that `firefox -profile`, geckodriver or Selenium made: as in a Chromium
  profile, its saved passwords and their key (`key4.db`, `logins.json`),
  cookies (`cookies.sqlite*`), session restore (`sessionstore.jsonlz4`,
  `sessionstore-backups/`), site storage (`storage/`, `webappsstore.sqlite*`),
  form history (`formhistory.sqlite*`) and Firefox Account sign-in
  (`signedInUser.json`) are hidden. Raticode finds them by their contents in
  `~/.cache`, `~/.local/share`, `$XDG_CACHE_HOME` and `$XDG_DATA_HOME` on Linux,
  `~/Library/Caches` on macOS and `~/.cache` on Windows; downloaded browsers such
  as `~/.cache/ms-playwright/chromium-*` stay readable. Rem's file guard holds
  them back too.
- Sandboxed turns can't read Steam's, the Minecraft launchers' and KDE
  Connect's sign-ins: Steam's `local.vdf`, `config/loginusers.vdf`,
  `config/config.vdf`, `ssfn*` sentry files and `config/htmlcache` cookies,
  Prism Launcher's `accounts.json`, the Minecraft launcher's
  `launcher_accounts*.json` and `launcher_msa_credentials*` files, and KDE
  Connect's and GSConnect's private keys, natively, in their Flatpak copies,
  on macOS and Windows, and where `XDG_DATA_HOME` or `XDG_CONFIG_HOME` moves
  them. Rem's file guard holds them back too.
- A hidden key or sign-in file, such as `~/.npmrc`, `~/.netrc` or a browser's
  `Local State`, stays hidden for the whole turn in write-limited unattended
  turns on Cursor, Copilot, OpenCode, Antigravity and Grok, in unattended Codex
  turns and in the MCP server sandbox when a program outside replaces it during
  the turn (an editor's save, a CLI refreshing its token) or creates it after
  the turn started. Before, the new file was readable for the rest of the turn.
- On Linux, unattended Claude Code turns (self-work, reviews, tasks handed to a
  worker) start Claude Code inside Raticode's bubblewrap, where the folder
  holding each file and folder Claude Code's sandbox hides, such as your home
  folder for `~/.netrc`, is covered for the whole turn. A hidden file replaced
  or created during the turn now stays hidden from a command that was already
  running, such as a long test run. Before, Claude Code's sandbox hid each file
  only as each command started, so a running command could read the new copy
  until it ended. Claude Code's `~/.claude.json`, `~/.claude` and account
  folder stay writable, its own sandbox and rules run inside unchanged, and
  where bubblewrap can't start the box the turn runs as before and Raticode logs
  it once.
- A hidden folder such as `~/.config/gh`, or the folder holding a hidden file
  such as `~/.docker`, stays hidden in unattended turns, unattended Codex runs
  and the MCP server sandbox when a program outside renames it away, deletes it
  or makes it again during the turn (signing out and in again, a tool saving
  its config folder under a temporary name). Before, the new folder and the
  sign-in in it were readable for the rest of the turn.
- A repair for a failed check, a missing report or an unreadable answer no
  longer makes the first review a later round, so that review's blockers send
  the work back instead of becoming follow-up notes.
- Sandboxed turns can't read `.env.production.local` and other `.env` files
  with two parts after `.env`, nor `.envrc`, `.dev.vars`, `secrets.toml`,
  `.npmrc`, `.pypirc`, Terraform `.tfvars` and `.tfstate`, or Google
  `client_secret*.json` and `service-account*.json` files in other projects;
  Rem's file guard and browser uploads hold them back too.
- Sandboxed turns can't read an AWS access key CSV or a Google
  service-account key JSON downloaded into Documents, Downloads or Desktop,
  whatever it is called: Raticode reads the first 4 KB of each `.csv` and
  `.json` file up to 64 KB there and remembers the answer until the file
  changes. They also can't read an AWS `rootkey.csv` or an OpenVPN `.ovpn`
  profile in other projects or those folders. A paired phone that asks Rem
  for any of these is locked, and Rem's browser uploads hold back the two names.
- Sandboxed turns can't read key files, such as a `devid.key` or a `.env`, in
  your Documents, Downloads and Desktop folders (and, on Linux, the folders
  `user-dirs.dirs` names for them inside your home folder), as they already
  couldn't in your other projects. A turn whose project is inside Documents
  keeps its own key files. Projects are searched first, so a large Downloads
  folder can't use up the 20,000-folder limit before them.
- Rem's **Sites Rem may not open** list also blocks an address written with a
  final dot (`evil.com.`).
- A Codex turn whose project `.codex/config.toml` is over 2 MiB doesn't start:
  Raticode can't read it to turn off the tool servers it may define.

- Unattended Copilot, OpenCode, Grok and Cursor turns can no longer write the
  global instruction files every later session of that CLI loads: Copilot's
  `copilot-instructions.md` and `instructions` folder in `~/.copilot` (or
  `COPILOT_HOME`), OpenCode's `AGENTS.md` in `~/.config/opencode` (or
  `XDG_CONFIG_HOME`), Grok's `AGENTS.md`, `CLAUDE.md` and their other spellings
  in `~/.grok`, and Cursor's user rules in `~/.cursor/rules`. A missing one
  reads as empty during the turn. Copilot's folder now follows `COPILOT_HOME`
  for these turns.
- Sandboxed turns (self-work, reviews, tasks handed to a worker and sandboxed
  workflow steps) can no longer read browser sign-ins: your Firefox, Chrome,
  Chromium, Brave, Edge and Vivaldi profiles, and the desktop app's own: the
  cookies and site storage of Raticode (chromium) tabs and the profiles the
  Browser's Raticode (gecko), Firefox, Chrome and Edge use. The app's logs stay
  readable. Before, such a turn could copy a site's sign-in cookie. A backend
  the app didn't start, such as the trigger scheduler Start at login runs, hides
  the app's sign-ins in its default profile folders too.
- Sandboxed turns can no longer read code editors' sign-ins, KDE Wallet or
  Ollama's key. In the profiles of Cursor, VS Code, VS Code Insiders, VSCodium,
  Windsurf and the Antigravity editor they lose the state database
  (`User/globalStorage/state.vscdb`, where Cursor keeps its sign-in token) and
  the editor's cookies and site storage; settings, keybindings and extensions
  stay readable. `~/.local/share/kwalletd` and `~/.ollama/id_ed25519` are hidden
  too. Unattended Cursor turns still sign in, since cursor-agent keeps its own
  sign-in elsewhere. Rem won't send a file from any place sandboxed turns can't
  read unless your message names it.
- Sandboxed turns can no longer read credential stores and browser profiles you
  moved with `XDG_CONFIG_HOME` or `XDG_DATA_HOME`, or with a tool's own variable:
  `GH_CONFIG_DIR`, `GNUPGHOME`, `CLOUDSDK_CONFIG`, `PASSWORD_STORE_DIR`,
  `DOCKER_CONFIG`, `AWS_SHARED_CREDENTIALS_FILE`, `AWS_CONFIG_FILE`, every file
  in `KUBECONFIG` and `ANDROID_USER_HOME`'s adb key. Before, only the home
  folder's own copies were hidden. Rem's file guard and the phone lock follow
  them too.
- Unattended Antigravity turns can no longer create or change `agy`'s shared
  hooks, plugins, sidecars, skills, workflows and global rules in
  `~/.gemini/config` (`hooks.json`, `config.json`, `plugins`, `sidecars`,
  `skills`, `workflows`, `workflows.json`, `global_workflows`, `rules`), or
  `GEMINI.md` and `AGENTS.md` in `~/.gemini` and `~/.gemini/config`. A missing
  one reads as empty during the turn. Before, a turn could plant a hook or
  plugin that the `agy` you run yourself would start. Checked with `agy`
  1.5.30, which still starts with them read-only.
- Unattended turns (self-work, reviews and tasks handed to a worker) start
  each local MCP server from Thread tools in an empty folder no turn can write,
  instead of the worktree, so `python -m NAME`, `npx` and relative paths no
  longer load code a turn planted there. A server whose program or an argument
  is a path in the turn's worktree, project, scratch or temp folder is left out
  with an **MCP server left out** entry in the trace. Threads you watch are
  unchanged.

- A task on a Claude Code account whose sign-in ran out no longer retries
  forever while Rem's chat or another account keeps answering on the same
  provider, posting a new "sign-in ran out" message each time. Only an answer
  on the same sign-in ends the wait; any other answer counts toward the 3 waits
  that stop the task. The default sign-in check also runs from your home folder
  instead of the backend's working folder.
- A website tab can no longer make one right-click send megabytes of element
  text to the app: the element's id, classes, attributes and links are cut to
  the sizes the app keeps before they leave the page.
- Emulator lane: a worker's build can no longer change the git settings or hooks
  of the folder it builds, or of a repository nested in it; a reviewer's run reads
  the work from the repository Raticode recorded, never from the task folder's
  `.git` file; and links planted on either side never decide which screenshots are
  copied or where they land.
- Rem's browser refuses to upload any file named like a sign-in, token or secret,
  anything in a credential or `.git` folder, and a file with a second hard link,
  not only key files.
- A decision's command evidence counts only when the command's own exit is proven:
  `pytest; true`, a `PATH` change before it, a function of the same name or another
  tool's input no longer count.
- The label on page text Rem reads never carries words from an `about:` address,
  and the app log no longer slows to seconds on long runs of token-like text.
- Source Control's automatic reads on the desktop and the phone, and the git
  commands Raticode runs on its own, no longer run a signature-checking program a
  folder's own Git config names. With `log.showSignature` and `gpg.program` set
  there, any `git log` or `git show` of a commit carrying a signature ran that
  program outside every sandbox. Reads that never fetch now also allow no
  transport, so git older than 2.44 can't fetch through a folder's remote either.
- History's per-Rem commit lookup resolves the folder it's given before checking
  that it's inside an open project, so `<project>/../elsewhere` and links out of
  the project are refused.
- The desktop app moves to Electron 45.7.0, which backports 84 upstream fixes to
  Chromium, V8, ANGLE, Dawn, Skia and WebRTC.
- The dependency audit's engine check now counts an Electron release whose notes
  say *Backported fixes from upstream* or *Updated Chromium to* as a security
  release. Electron lists Chromium's security fixes that way and never by CVE, so
  the check had passed every recent Electron security release.
- The desktop app's `semver` copies move to 6.3.2 and 7.8.6, which fix a slow
  parse of crafted version ranges (GHSA-rfgr-cjwv-66j6). The updater ships one
  of those copies.
- (phone) The built-in browser moves to GeckoView 162.0.1, the Firefox 162.0.1
  engine. Firefox 162 (MFSA 2026-136), 161.0.1 (MFSA 2026-139) and 162.0.1
  (MFSA 2026-142) fix 63 high-rated engine bugs between them, including several
  sandbox escapes.
- Source Control: the desktop app's automatic reads (history, change markers, diffs) no longer fetch
  a missing object. A folder whose own Git config named a promisor remote and a
  `core.sshCommand` got that command run as soon as Source Control read a commit
  whose object had been deleted.
- Source Control on the phone and Rem's own project reads (project scans, objective
  ideas, matching a project between paired computers) no longer fetch a missing
  object either. Creating a task's worktree, landing and review diffs still
  download what they need, so a real partial clone still checks out.
- Decisions: a committed decision record that opens with `---` and never closes it
  no longer holds the backend: one of 64 KB with blank lines took 17 seconds to
  read, while the records lock was held.
- Source Control: **Stage this change** and **Unstage this change** turn off Git
  hooks for that command: the hooks folder and every hook named in config,
  including one whose name contains `=`. A repository an agent built to look
  like a linked worktree of the project, an agent's repository in a project
  folder that isn't itself a repository, or an opened project that is the
  agent's own repository could still get its `post-index-change` hook run. The
  whole-file **Stage** and **Commit** keep your repository's hooks.
- Source Control: the desktop app's automatic status and diff reads turn off a
  folder's own filters, text converters, external diffs and hooks even when
  their names contain `=`. Before, `filter.x=y.clean` was read as the setting
  `filter.x`, so a planted filter still ran, and a hook named with a space and
  `=` made every read, and **Stage this change**, fail.
- Rem and the Second Brain read PDFs with pypdf 7.2.0, which caps memory for a
  PDF's embedded-file list and indexed color tables and checks font map sizes
  before splitting them.
- Rem: with **Check UI changes from screenshots** on, a changed Python file of
  blank lines no longer holds up the whole backend for minutes while the review
  looks for screen code.
- Rem: a FIFO or link a write-limited Cursor turn leaves as Cursor's
  `auth.json` no longer makes the next Cursor turn wait forever before it starts.
- Trigger webhooks handle at most 8 calls at once, and a call that takes more
  than 15 seconds in total is closed without starting a run (with `408` once
  its headers arrived). Before, a caller with no token could hold a thread
  forever by sending a byte every few seconds.
- RT Computer Use never opens, clicks or types in a terminal, a code editor
  (including JetBrains IDEs and Neovim apps), a file manager, system
  settings, an app launcher or run dialog, a password manager, an
  authenticator app, a password prompt, a clipboard manager, a crypto
  wallet, a VM or remote-desktop viewer, or Raticode itself. On X11 it finds
  a window's program from the X server's record, not only from the window's
  name, and these windows are blacked out of its screenshots. Desktop-wide
  shortcuts such as Super, Alt+F2 and Ctrl+Alt combinations are refused in
  both modes.
- RT Computer Use in Manual mode asks before Rem's first action in each app
  (a drag asks for the app it drops into too), before sending, posting,
  deleting, paying, buying or changing a password, before the first Enter in
  each app, and before every paste of what you copied. Both modes stop with
  a warning before Rem shares a password, key or card number with someone,
  even one from a sign-in screen or a message you sent earlier. Rem checks
  which window has focus before each key and stops typing if it moves.
  Answering **Stop** to Rem's question ends its access.
- RT Computer Use's and Rem's Browser's access lasts for one turn and ends
  when the turn ends, when you choose **Stop**, or when the backend stops or
  restarts, crash included; a request still arriving then is refused, and
  live voice stops too. Other turns, tasks, reviews and workflow steps can't
  read the file that grants it. A late answer from the phone or after a
  restart can't settle a newer request.
- Unattended turns can't read `.env` and key files in Rem's other projects
  and the folders next to them; each turn keeps only its own project's,
  worktree's and scratch folder's.
- Sandboxed turns hide the sign-ins of every Electron or Chromium-based app
  and the state database of every VS Code-family editor, found by their
  contents, not only those of the apps named before. Local State, saved
  passwords and saved form data are hidden too; settings, logs and
  extensions stay readable.
- Files that give providers MCP tokens and secret keys are written to a
  folder in the data folder that every sandbox hides, instead of `/tmp`, and
  leftovers are removed when the backend starts.
- A submodule folder under `.git/modules` that the sandbox can't read is
  read-only to the next turn as a whole again, so a turn can't hide a
  submodule's git settings from the next one. A 0.7 sandbox change had
  dropped this.
- Unattended Cursor, Copilot, OpenCode, Antigravity and Grok turns that may
  not push can still commit but no longer push.
- Only the commit the review accepted lands. A commit made after the review
  started sends the work back to a fresh review.
- A paired desktop's messages, new threads, edits, approvals, handed-over
  tasks and Desktop work to this computer pass the same check as phone
  messages. A flagged request is refused and locks that desktop until
  **Unlock** in **Settings > Devices**, which shows why; reads and Stop still
  work. A locked desktop can't hand over tasks or send Desktop work, and its
  queued tasks wait until you unlock it.
- Workflows: a secret or password a parent workflow passes to a child stays
  redacted inside the child. Redaction also catches a secret's URL-encoded,
  JSON-escaped and HTML-escaped forms, a number equal to a secret and
  overlapping secrets, so an HTTP request's recorded address never holds
  one. The HTTP request step's `secret-fields` redacts the request fields it
  names, and checking the workflow refuses an entry it doesn't know.
- The HTTP request step looks each host up once and connects to the address
  it checked. It and page fetches also refuse multicast, reserved and
  unspecified addresses.
- The app log hides Google, xAI, Stripe, GitLab, npm and Hugging Face keys,
  web tokens, cookies, private keys and signed web address values.
- Rem's browser profile is emptied of cookies, site storage and cache when
  Raticode starts and whenever no task holds the browser, keeping only the
  sign-ins you shared.
- The final screenshot kept as a run's evidence, and worktree setup's
  package checks, never follow a link a worker left.
- Emulator lane: a device test won't run from a shared lane folder in
  `/var/tmp` that is a link, belongs to another account or is open to other
  accounts. The reason says how to fix it.
- Pillow 13.0.0, which Raticode uses, has an advisory with no fixed release
  yet (GHSA-rr9w-vmjp-9cg9: dividing the smallest 32-bit integer by -1 in
  `ImageMath` crashes the process). Raticode never calls `ImageMath`, so the
  release's dependency audit allows this one advisory for this exact version
  until 31 January 2027, and Raticode moves to the fixed Pillow once it ships.

## 0.7.2 - 2026-12-07

Changes since the `v0.7.1` tag. Raticode Mobile 0.41.0 ships alongside it from
its own `mobile-v0.41.0` tag; its changes are marked (phone) and listed in full
in `mobile/android/README.md`.

### Added

- Rem: **Mine** at the top of the Conversations pane, and of the phone's
  Conversations screen, lists every conversation thread you started or replied
  in, read or not, in the usual sections. It stays on until you turn it off.
  With a Rem picked at the top of the chat, the pane lists only that Rem's
  threads.

### Changed

- Rem: checking UI changes from screenshots is now a setting, off by default:
  **Settings > Rem > Commits and landing > Check UI changes from screenshots**,
  or `Raticode rem screenshot-review set on`. With it off, workers and
  reviewers get no screenshot instructions and no work goes back for
  screenshots. With it on, every provider's reviewer counts, including Codex,
  whose image views are read from its own session log.
- Rem answers each batch of messages as soon as it's ready. Messages you send
  while Rem replies wait the usual 10 seconds, then get a reply of their own
  beside the one Rem is still writing, up to 5 at a time for each Rem,
  added Rems included. Each reply has its own progress line and **Cancel**,
  which stops that reply alone (phone). **Read now** while Rem replies reads
  the waiting messages into a new reply instead of doing nothing, and
  `Raticode rem say --wait` waits for the reply to its own message.

### Fixed

- Raticode Mobile: Rem's chat no longer makes you wait for Rem's reply before
  sending the next message. The message box empties as you tap **Send** and stays
  free while Rem replies, so several messages go in a row, in order. As on the
  desktop, they wait unread for the usual 10 seconds, then Rem reads them together
  and answers them beside the reply it's still writing. Suggested replies and
  **Share to Rem** don't wait for the reply either. A message still waiting on the
  phone for its files stays first: one sent before it has gone comes back with the
  reason instead of overtaking it.
- Source Control: **Stage this change** and **Unstage this change** refuse a file in a
  Git repository inside the open project's repository, such as a folder an agent
  made its own repository. Writing that repository's index ran its own hooks as
  you, outside every sandbox. Linked worktrees inside the project still work, and
  so does a project that is itself a repository inside another one, such as a
  home folder kept in Git.
- The screenshot review no longer waits forever on a changed file a worker
  replaced with a FIFO, and no longer follows a link the worker made. The
  final screenshot is copied from the file that was checked, so one swapped
  afterwards can't put a link or a larger file in the evidence folder.
- Changes to the screenshot review's own code no longer count as a screen
  change.
- The screenshot review counts a screenshot the reviewer opened in any turn of
  the review, including the reply that restates its verdict, even when the
  provider numbers its tool calls afresh in each turn, as Antigravity does.
- The screenshot review counts the screenshots a worker's result links wherever
  they were saved, such as an emulator test's screenshots in `/var/tmp`, and a
  copy the reviewer made of a screenshot it opened. Before, only the review's
  own folders counted, so such work was sent back on every review and stopped
  without landing. When the review never opens the worker's linked screenshots,
  the work is no longer sent back for them: Raticode reviews it once more, then
  stops and names them.
- A reviewer that can't take its own screenshots, such as one checking a phone
  change with no emulator where it runs, judges the screenshots the worker
  linked and took during the task. Once it has opened them, the work lands.
  Before, it sent the work back for screenshots the worker had already taken,
  until the task stopped in **Needs you**. Work with no screenshots still goes
  back.
- The screenshot review counts a Read by an agent a Claude Code reviewer started.
  When that Read arrived while the reviewer was still writing, it was dropped.
  Asking an agent to look, searching for the file or listing it no longer counts
  as a look.
- A Python, Kotlin or Java file that only holds a page's HTML in a string no
  longer counts as a screen change.
- Copilot tasks and reviews finish again. Copilot 1.0.114 and later end their
  output in a new way, which Raticode read as an unfinished turn.
- Cursor, Copilot and OpenCode reviewers keep their shell inside the write limit,
  so they can take their own screenshots, and a Copilot reviewer may open its
  screenshot folder and the worker's evidence folder outside the project.
- Unattended Cursor turns and reviews no longer fail writing their sandbox policy:
  `~/.cursor/sandbox-policies` is a throwaway folder of the turn's own. Cursor's
  and OpenCode's folders follow the XDG variables when they are set.
- An unattended Cursor turn whose sign-in is in the keyring, and an Antigravity
  turn whose agy says "authentication failed or timed out", show Blocked with
  the sign-in to set up (`CURSOR_API_KEY`, or agy's API key).
- When Raticode stops listening for phones, or stops listening on the
  computer's old Tailscale address after it changes, it ends the phones'
  open connections right away instead of waiting for each one to time out,
  including a phone that connects just as it stops.
- A browser extension removed and added again in a later session opens its
  popup again instead of a blank sheet. The first start after this update
  rebuilds the browser's saved extension details once (phone).
- Rem's landing check no longer holds work back for a branch a task only read
  or bookmarked, such as `git log`, `merge-tree` or a backup of `dev`. It
  counts commits made inside a wrapped shell such as `bash -lc` again, reads a
  folder with spaces whole, and lets go of a branch it wrongly saved as the
  task's.
- Running tasks are no longer stopped as outside the approved folders when the
  window renews folder access late. The desktop renews it 5 minutes before it
  runs out, on its own timer, so a busy or frozen window no longer misses it.
  It takes effect once the app restarts.
- When one of Raticode's own send-backs, such as a UI passed without a
  screenshot it could show, comes back word for word after a repair, the task
  stops in **Needs you** instead of repeating it. A reviewer's own findings
  still get the usual two repairs.

### Dependencies

- Python: pypdf 7.1.1, pytest-asyncio 1.5.0, sherpa-onnx 2.0.3, typer 0.29.2
  and watchdog 7.1.1. App: Vite 8.4.1, react-router-dom 7.18.7 and postcss
  8.5.34. Phone: Android Gradle plugin 9.5.3, Gradle 9.9.3, CameraX 1.7.0 and
  commonmark 0.33.0.

### Security

- The release npm audit gate passes again. The build tools now use minimatch
  11.0.11 and tar 7.5.24, which fixes both minimatch advisories and one tar
  advisory. Two new node-tar advisories reach only electron-builder and
  node-gyp at build time and are fixed only in tar 8, which breaks node-gyp's
  rebuild of the terminal, so they join the other tar advisories as reviewed
  exceptions. Those exceptions now expire on 7 January.

## 0.7.1 - 2026-12-06

Changes since the `v0.7.0` tag. Raticode Mobile 0.40.0 ships alongside it from
its own `mobile-v0.40.0` tag; its changes are marked (phone) and listed in full
in `mobile/android/README.md`.

### Added

- Conversations: a **For you** section above **Unread** lists unread threads
  you started or replied in, and the computer decides which those are, so the
  phone lists the same ones. Click **Pinned**, **For you**, **Unread** or
  **Read** to close or open that section; closed sections stay closed on this
  computer (phone).
- Conversations show each message as Rem's chat does: formatted words,
  clickable links, file paths and ticket keys, file tiles, **Show more**, and a
  task line that opens the task (phone).
- An unread thread's **3 replies** in Rem's chat has a blue dot, and reading a
  thread's replies in the chat marks it read. The phone's **⋮** menu counts
  unread threads (phone).
- Source Control: **Fetch** downloads new commits without changing your branch,
  and the line under the branch says when it was last fetched. A Pull that
  can't fast-forward, or a Push the remote refuses, says why and offers
  **Rebase onto** the upstream. Stage or unstage one change of a file from its
  diff with the **+** button in the margin or **Stage this change**.
- Rem's reviewer checks work that changes a screen from headless screenshots
  before accepting it, and sends the work back with each problem it saw. The
  final screenshot of an accepted pass is kept with the run's evidence and
  linked from the thread, ticket and chat update.
- Second Brain's **Reports** page and sidebar list reports newest first, with
  **Filter reports**, and a report Rem saved shows its question first.
- Open replies in Rem's chat end with a second **Hide replies** under the
  last one, so a long conversation closes without scrolling back up (phone).

### Changed

- The phone's Rem page header shows only your Rems, each with its real picture
  in its own colour, and one **⋮** menu for Tasks, Search chat, Conversations,
  Memory and Decisions. The row swipes sideways when the Rems don't fit (phone).
- Times on the phone's Conversations screen and in Rem's task lines read as on
  the desktop (*Yesterday, 4:30 PM*, *Next tomorrow 7:00 AM*) and follow the
  phone's 24-hour setting (phone).
- **Working**, **Paused** and error text in Settings › Rem and the board's
  sidebar read at 4.5:1 or more in both themes.
- Stage all, Unstage all and Discard all change the whole group with one git
  command.
- Installed packages that don't match the lockfile are no longer linked into
  new worktrees, and the setup result names the package.
- Rem's own messages and the line while Rem replies show Rem's picture instead
  of a rat icon, as added Rems' messages show theirs; so do the side pane and
  settings pane headings with Rem picked (phone).
- A self-work window that would end before it starts says so instead of saying
  its end has passed, and `Raticode selfwork window` and `stop-when` name a bad
  time or day instead of a vague refusal.

### Fixed

- The phone no longer closes when you open an unread conversation thread or
  Settings › Rems (phone).
- Right after the phone reconnects, a tapped file link or button waits for the
  computer instead of saying to update a computer that is already current
  (phone).
- Files under a group of Rem's chat replies open on the phone again instead of
  saying the message is gone (phone).
- Typing in Rem's message box no longer waits behind a slow save, so phone
  requests stop queuing behind it, and a long run of blank lines no longer
  stalls Rem's chat.
- One Rem's self-work no longer stops another Rem's self-work in a project only
  the other Rem has. A research proposal hands its ticket only to a Rem that
  works in that project, and a new Rem never reuses a live or removed Rem's id.
- Self-work's start and end notices no longer hide each other, and background
  notices say self-work once per round.
- A Rem's provider, models or accounts sent as a list or object get a plain
  refusal instead of a server error.
- Cancelling an account sign-in, setup command, page render or PDF read stops
  every helper program it started.
- Summaries on Cursor, Copilot and OpenCode reach the provider when Raticode's
  temporary folder is inside a home folder.
- Source Control no longer leaves git's index lock behind when staging can't
  make its temporary folder.
- Workflows: CSV loops pick a semicolon or tab separator even when quoted
  headers contain commas, and stop at the file and line of a badly quoted row
  instead of merging data. Row editors keep empty script arguments and a
  `__proto__` name. Open-resource checks refuse `file:` addresses before a run.
  An email notification stops at a refused sign-in instead of resending the
  password.
- Trigger webhooks answer a malformed or very long `Content-Length` with 400
  instead of dropping the connection.
- Rem CLI usage mistakes get the normal error reply and exit 2 instead of a
  crash.
- Project scans count the remote's default branch as a landing branch.

### Security

- A repository nested inside a worker's checkout can no longer run its own
  programs (filters, diff tools, hooks) when Raticode reads status, stages,
  commits leftovers, shows diffs, or when Source Control stages, stashes,
  switches, merges or rebases.
- A sandboxed turn can no longer change or create the git settings of a nested
  repository, a worktree's submodules or a submodule inside a submodule,
  including through a `.git` or `commondir` file padded past 4,096 bytes.
  Every part of Raticode reads a `.git` file the way git does.
- Unattended runs can no longer reach other programs' Unix sockets on this
  computer, or redirect a provider's linked folder by renaming a folder above
  it.
- A worktree setup approved to run write-limited asks again instead of running
  with full access when bubblewrap goes away.
- Summaries of long threads on Cursor, Copilot and OpenCode no longer load the
  project's hooks, plugins or MCP servers.
- A web page step, Second Brain web capture, link preview or chat image can no
  longer be held open by a site that sends its headers slowly.
- Agent and common LLM task steps never save a password input to their memory,
  and password inputs are redacted like secrets.
- The backend ships filelock 4.3.3, which fixes the lock advisories published
  on 4 December.
- Resume, Run again and Run from here check a saved file path that climbs out
  of an earlier run's files folder with `..` like any other file, instead of
  reusing it as that run's copy.

## 0.7.0 - 2026-12-05

Changes since the `v0.6.2` tag. Raticode Mobile 0.39.0 ships alongside it from
its own `mobile-v0.39.0` tag; its changes are in `mobile/android/README.md`.

### Added

- Several Rems: add Rems in **Settings > Rem > Rems**, each with its own name,
  picture, "what it's for" text, enabled projects (several Rems can share one),
  objectives, max threads, self-work switches, chat and work models and coding
  agent accounts. The default Rem keeps the name Rem and can't be removed. Rem
  reads every message first and routes requests for work in another Rem's
  projects to the Rem that fits, shown only as a small "Auto-routed to NAME"
  line; quick questions stay with Rem. `@Name` in the message box sends to a
  Rem, with suggestions as you type and Enter or Tab to complete. Several Rems
  reply at the same time. Pictures at the top of Rem's chat filter it to one
  Rem. On the board each Rem is its own assignee, and a Rem asked to can file
  or give tickets to another Rem. Rems in one project work in their own
  worktrees and land on its landing branch after a rebase onto the newest tip.
  Same on the phone, and `Raticode rem rems` from the CLI.

- Settings > Rem > Landing: turn off automatic landing for every project or
  one, so finished work stays on its task's branch and worktree, and set a
  default landing branch for projects with no landing branch decision. Each
  open project's branch there is its landing branch decision. Tell Rem to land
  one task's work elsewhere ("land this on release") or to leave it on its
  branch, or ask Rem in chat (desktop or phone) to change the settings; its
  reply shows the before and after. `Raticode rem landing show` and `set` do
  the same from the CLI. A task told to land on a branch Raticode can't use
  stops before any work and says why: the repository has no such branch, the
  project has no worktree skill on, or the request also says not to land it
  there. Only a develop or maintain task in a project can name a branch or
  stay on its branch, so the choice is never quietly dropped. The
  phone has no landing screen: change it by asking Rem, or edit a project's
  landing branch decision on the phone's Decisions screen.

- Rem waits until you've finished before it reads: 10 seconds after your last
  message, longer while you type or dictate, then it reads every unread
  message together. The line under the chat counts down, **Read now** skips
  the wait, and your messages show one check until Rem reads them and two
  after. Under a message Rem hasn't read, **Edit** and **Take back** let you
  change it first. **Cancel** beside Rem's progress line stops a reply it is
  still reading or thinking about, and **Edit** under your cancelled message
  sends a changed one in its place. On the desktop and the phone.

- The Up arrow in Rem's empty message box puts your newest message Rem
  hasn't read back in the box to change, as its Edit does.

- Conversation threads: Rem's answers, the tasks they start and their files
  fold under the message they answer, with **3 replies** to open them, and a
  task keeps one thread for all its messages. A task's update replies to the
  card that started it, which then ends with **Go to result**. The
  **Conversations** side pane, and the conversation threads button on the
  phone, list every thread in Pinned, Unread and Read, with the pictures of
  the Rems that wrote in it, who started it and its number of replies. Pin,
  rename and mark threads there or with `Raticode rem conversation-thread`.

- The Rem plugin shows one Rem at a time: pick a Rem's picture at the top of
  the chat, the side pane or its settings pane to see only its messages,
  tasks and objectives. The gear beside search opens that Rem's settings
  beside its chat.

- A self-work report is a table of numbers Raticode counts from its own
  records: how long it ran, tasks by how they ended, the success rate,
  commits landed, tokens and tickets completed, then each project's share.
  **Tasks** under it lists each task, on the desktop and the phone.

- A ticket's **History and comments** begins with who created it and which Rem
  it is assigned to, on the desktop, the phone and the CLI.

- Each ticket has an **Evidence** section listing the files its workers linked
  in their replies, with who linked each and when, on the desktop and the
  phone.

- HTML files in chat open as their page instead of their code, with no
  scripts and nothing loaded from the network. Reports Rem links show in its
  chat as one row with **Preview** and **Open**. A message's pictures sit in a
  grid and open as a set to step through, and the picture viewer zooms and
  pans like the phone's.

- On the phone, **Edit** on your latest message in a thread runs it again with
  the new text, and **Fork thread from here** copies a thread up to a message
  into a new one.

- Raticode makes each Rem task's worktree from local dev before the worker
  starts and lands the work only after the review accepts it, then removes
  the worktree and branch unless something still needs them. New worktrees
  link the project's installed packages when the committed lockfile matches,
  with no setup file, and you can approve a setup file by telling Rem in chat.

- Rem's sidebar button and the app icon show how many things need you, and
  the tray menu starts with that count, **Open what needs you** and a **Pause
  all triggers** checkbox.

- **Reload Window** in the View menu and the command palette (Ctrl+R, Cmd+R on
  macOS), a right-click menu in the studio with spelling fixes, Cut, Copy and
  Paste, and a window title that names the file, workflow or plugin in front
  and its project.

- The main window can shrink to 640×480 for half-screen snapping. Settings >
  Rem is grouped into short folding sections.

- Rem's chat says when its provider timed out and tries the reply again twice
  before showing an error. Antigravity's `-xhigh` models show as an Extra High
  effort of their model.

- Triggered workflows list Rem task steps that run without a sandbox, and
  adding a trigger to such a workflow asks you to confirm. A task's worker
  treats instructions a webhook or file wrote as outside text.

### Changed

- The top of Rem's chat, on the desktop and the phone, is now every Rem's
  picture instead of Rem's rat face and a status line such as "Working on 2
  things". A Rem's picture pulses in its own colour while it works, with the
  number of things it's working on over it; an idle one is still. Screen
  readers hear the count, and reduced motion keeps the ring still. On the
  phone, the list button beside search opens Rem's Tasks.
- Asking Rem in chat to change a landing branch needs words of yours that name
  that branch, and a release branch (`main`, `master`, `stage` or `test`) can
  only be chosen in Settings > Rem > Landing, the CLI or the project's landing
  branch decision. Unattended turns can no longer create a missing
  `config.worktree` in their worktree's git folder, nor read a headless
  backend's owner token or the other coding agents' sign-ins. Previewing an
  HTML file full of unclosed picture tags no longer freezes the window.

- Raticode's window reopens at the size and place you left it, maximized only
  if it was, instead of always maximized. The first start still opens
  maximized, and a window left on a screen that is no longer connected opens
  on the main screen.

### Fixed

- An added Rem's coding agent account set back to **Same as Rem** on the
  desktop follows Rem's account again, instead of the provider's default
  sign-in. On the phone, **Its own** model starts from what **Same as Rem**
  ran, as on the desktop, rather than the first provider's first model, and
  **Same as Rem** says what it runs. The phone also shows a self-work
  report's long rows in full, keeps a reply group together while the chat is
  filtered to one Rem, names a task's state in words in a conversation
  thread, keeps old pinned threads in **Conversations**, uses the report's
  own words (**Blocked**, **Failed**), stops the daily cap at 1% instead of
  quietly turning Allowance use off, allows the desktop's 500-character
  ticket titles, calls the column **In review**, and offers **Unassigned**
  only when a ticket has no Rem.

- Pace to reset paces an account's 5-hour window as well as its weekly one.
  It used to pace only the weekly window, from the week's start, so a burst
  early in the week (a Codex week that began with 10% used in half an hour)
  held self-work for 15 hours until a week-long line caught up, and the 5-hour
  window only stopped new work at 90%. Now the 5-hour window has its own line
  to the aim at its reset, so its work is spread over the whole 5 hours. The
  weekly line is the higher of the week-long line and this 5-hour window's
  share of what is left of the week. So a burst is spread over the rest of the
  week, and using up 5-hour window after 5-hour window can't run the week out.
  The hold message names the window that holds new work, on the desktop, the
  phone and the CLI. Antigravity's "5h" windows count as 5-hour windows, for
  pacing and usage alerts.
- A self-work report is posted once per period. With a second Rem added, the
  self-work report could repeat every few seconds, all night, in that Rem's
  chat. Each Rem's report now lists only its own tasks and tickets. A period in
  which self-work started and changed nothing, even with earlier tasks still
  running, gets a line in the running report instead of a chat report.
- Self-work ending no longer stops Rem's other saves for 10 to 25 seconds,
  whether its window ended, you turned it off, you cancelled its window or its
  stop condition was met. The report of what self-work did was read from every
  self-work run's record while holding Rem's database, decoding each run's full
  worker traces. It now reads only the fields the report shows, before the
  save, so the save itself takes a few milliseconds.

- A Rem set to Codex with no model of its own runs Codex's default model
  instead of Rem's Claude model, and a model never carries over to another
  provider. Each Rem's settings pick its work and chat provider, model and
  effort in the same picker as a thread, with **Same as Rem** to follow Rem,
  also when adding a Rem; the phone uses its thread menus too. Rems and their
  waiting tasks saved with a model from another maker are cleared on start.

- With a light color theme, Raticode no longer opens on a near-black window:
  the startup screen and the window behind it use the theme you last had, or
  the system's theme on a first start, and the Browser's own window follows
  it too.

- A reviewer can now read the evidence folder of the run it checks, such as a
  spec the worker saved there, but can't change it. A Claude Code reviewer's
  shell couldn't open the folder before, so a worker that pointed to a spec in
  its evidence couldn't be checked against it. Other runs' scratch folders
  stay hidden from a Claude Code reviewer.
- Rem's update for a finished task no longer tells you to review and land work
  Raticode already landed: it is told whether Raticode landed the work after
  the review (and on which branch and commit) or left it on its branch, which
  outranks the worker's result written before the review. Rem's chat now knows
  how landing works and stops telling workers to land work themselves.
- A git quarantine record planted in Raticode's data folder, which Codex turns
  may write, can no longer make Raticode delete a folder of yours when it
  cleans up after a stopped backend: only records naming a folder Raticode
  made are followed. Codex turns and workflow steps also can't change another
  turn's git wrapper any more.
- Raticode moves a reused task branch onto the landing branch only while the
  worktree is still on that branch. Before, a worker that switched its
  worktree to another branch, such as `main`, had Raticode rebase that branch.
- The release's npm audit passes again: cross-spawn moves to 7.1.2 for a
  critical Windows command-injection advisory and glob to 13.0.7, both in
  build tools only.
- A Rem task that was running when Raticode quit or restarted its backend, as
  turning a Feature Preview on or off does, carries on
  when the backend starts again. Before, it ended as "Work stopped", its
  ticket moved to **Blocked**, and it waited for you to resume it.
- Self-work keeps to each project's level of effort when only one task can
  start at a time, as under the allowance's pace: the next start goes to the
  project furthest behind its level of effort in thread-minutes over the last
  6 hours, so 50/50 takes turns and 40/30/30 follows its numbers. Before, the
  project whose work came first won every start and could work alone for
  hours. The status line names whose turn is next, and a project with nothing
  to start lends its turn without losing it.

### Security

- The desktop app moves to Electron 45.6.1 (Chromium 156.0.8078.129), which
  carries Chromium's 151 security fixes from its 1 December update, 15 of them
  rated critical, for the web pages and files Raticode shows.
- DOMPurify moves to 3.5.1 for GHSA-hrxw-jjj6-2g2j, where output it had made
  template-safe could turn back into a template expression when read again.
  Raticode doesn't use that option, but the code editor ships DOMPurify.
- Several Rems: a Rem's self-work switches take only on or off, so a value
  such as `1` can no longer turn on "Approve its own backlog tickets" without
  its confirmation. Each Rem keeps its own self-work windows and stop
  condition, so a window for Rem no longer turns on self-work for a Rem you
  left off.
- Thread summaries on Claude Code no longer load the project's own Claude Code
  settings, whose hooks would run outside any sandbox.
- Unattended Cursor, Copilot, OpenCode, Antigravity and Grok turns, and
  worktree setup commands on Linux, can no longer reach your session bus, SSH
  agent or display. Their sandbox made the disk read-only but left the sockets
  in `/run/user/<uid>` connectable, so a turn could ask systemd to run a
  program outside the sandbox or read the system keyring. A provider whose only
  sign-in is in the keyring can't sign in during those unattended turns.
- Unattended Codex turns (self-work, reviews and tasks a paired desktop
  handed over) and Codex workflow agent steps can no longer
  reach your session bus, keyring, SSH and GPG agents or display either.
  Codex's permission profile now denies `/run/user/<uid>`, the system bus,
  `/tmp/.X11-unix` and an SSH agent folder kept elsewhere, the X cookie file
  is hidden, and the variables naming those sockets are unset. Codex itself
  keeps the session bus when its own sign-in is in the keyring. Codex turns
  you watch keep your sockets.
- Unattended Cursor, Copilot, OpenCode, Antigravity and Grok turns in a
  plain checkout, whose `.git` is a folder inside the project, can no longer
  change its `hooks`, `config`, `config.worktree` or `info`, which name
  programs git you run later outside the turn starts, or its `commondir` and
  `gitdir`, which could send git to a folder the turn wrote. The project's
  own linked worktrees keep their admin files and `.git` files the same way.
  They could already write none of these in a linked worktree. Commits still
  work; a missing `commondir` is written as `.`, which git reads as no file.
- Sandboxed commands can no longer reach Raticode's own single-instance
  socket (`/tmp/scoped_dir*/SingletonSocket` on Linux), through which a
  command could have made the running app open links, toggle dictation or
  press workflow shortcuts. Unattended turns, MCP servers and unattended Codex
  turns now hide its folder with your session's other sockets.
- The summary Raticode makes of a long thread's older messages runs with no
  tools. On Claude Code it had Read, Glob, Grep and LSP with no sandbox, so
  text in the transcript could have it read a file such as `~/.ssh` into the
  summary; it now gets no tools, no MCP servers and no allow rules. On Codex
  its read-only sandbox now hides the home credential stores, a headless
  backend's owner token and your session's sockets, as an unattended Codex
  turn's does.
- A task's own landing branch can no longer be a release branch (`main`,
  `master`, `stage` or `test`) unless it is already the project's landing
  branch: the task stops before any work and says how to set it in Settings.
  Rem writes a task's recipe, sometimes from a ticket's or a worker's text, so
  a task could land work straight on the branch the app runs from. Only the
  user's own message can name a branch for a task, never queued work.
- The release npm audit gate passes again. node-tar's 18 new advisories and a
  new minimatch advisory reach only electron-builder and node-gyp at build
  time, and their fixes need tar 8 and minimatch 11, which those tools can't
  use yet, so each has a reviewed exception that expires on 15 December.
- Unattended worktree turns and workflow agent steps can no longer write the
  repository's shared git `objects` folder, where a turn could replace an
  object `dev` already uses. Their new commits go to a folder of the turn's
  own; when the turn ends, Raticode checks every object against its name
  (`git index-pack --strict` for packs), copies in only the ones the
  repository lacks, never overwrites one and logs any it refuses. A `git`
  wrapper on the turn's `PATH` keeps that folder to the worktree's own
  repository, so git in other repositories, submodules and clones works as
  usual. The wrapper sits in the data folder, where the turn can read it
  but never change it.

### Removed

- Organizations is gone: the plugin, its Feature Preview switch, the phone's
  Organizations pages, the `Raticode org` commands (now a stub that says it was
  removed) and its tickets on the board. On the first start, Raticode writes
  everything the organizations database held to
  `organizations-export-<date>/` in the data folder, then deletes the database
  and the organization worker folders. Several Rems replace it.
- Swarms are gone: the Swarms plugin, the `Raticode swarm` commands, Rem's
  swarm tool and its **Swarm access** setting, and swarm controls on the
  phone. Swarm data saved in the data
  folder stays where it is, and Raticode ignores it.

## 0.6.2 - 2026-11-28

Changes since the `v0.6.1` tag. Raticode Mobile 0.38.0 ships alongside it from
its own `mobile-v0.38.0` tag; its changes are marked (phone).

### Added

- After an update, the toolbar says **Raticode updated to X.Y.Z** with a
  **What's new** button that shows these notes; **Help › What's New** opens
  them any time.
- The **Help** menu has Documentation, Keyboard Shortcuts, Troubleshooting,
  Report a Problem and About Raticode, and the phone's More page has Help
  (phone).
- Terminal: Ctrl+click (Cmd+click on macOS) opens web links and file paths in
  the output, including Windows paths, Python traceback lines and compiler
  `file(line,column)` output; a find bar searches the output (Ctrl+Shift+F,
  Command+F on a Mac, or the right-click menu).
- Workflows: copy, cut and paste nodes in the graph, within one workflow or
  into another; "Did you mean" hints become one-click fixes in the editor and
  in Problems; every node field shows a line of help in the inspector; cron
  schedules read in words with their next run times; Run again, Resume and Run
  workflow say why they're off.
- A crash or forced quit loses at most the step that was running, so Resume no
  longer redoes finished steps. Quit and Restart to update name the workflow
  runs they would cut off and ask first.
- A failed run's history line and run lists name the step that failed and its
  exit code, on the desktop and the phone (phone).
- File triggers run every changed file (past 256, the next run takes the
  rest), and a trigger that is on but can't fire says why in its history.
- HTTP request steps wait as long as a busy server asks before retrying, up to
  5 minutes.
- Rem tickets can be edited from their sheet on the desktop and their page on
  the phone (phone). Quick open finds board tickets by key or title.
- Each of Rem's projects has its own self-work objectives and a level of
  effort that splits self-work's threads between projects; objectives move
  between the global list and a project, fold stale ones under **Stale**, and
  can be edited on the phone (phone). **Ask Rem** writes 3 to 5 broad
  objectives for a project.
- Files a Rem message or a worker's reply links show as attachments under it,
  on desktop and phone (phone), and screenshots and logs a sandboxed worker
  links stay in a kept evidence folder so their tiles still open later.
- A crash in one desktop view shows **Reload this view** in that view instead
  of replacing the whole window.
- Thread chats show a new-messages button when replies arrive while you read
  further up.
- Second Brain's **Index needs attention** warning opens the saved error and
  offers **Rebuild index**.
- New workflow says when a starter's app is missing and lets you pick an
  installed one.
- With the desktop app open, the CLI says so instead of telling you to start a
  second backend.
- The phone's task screen reads Custom schedules in words and shows the
  review's Notes (phone).
- Organization settings take durations in minutes, hours or days, and a due
  date from a date and time picker.
- A Facebook or YouTube copy Raticode couldn't delete shows on the post in
  Problems and backs off instead of retrying every 15 seconds.
- Source control rows say each change in words.

### Changed

- The desktop app moves to Electron 45.5.0 (Chromium 156.0.8078.109).
- Rem's spinners and progress bars move smoothly, and dismissing updates or
  checking and removing objectives happens at once.
- Rem no longer adds objectives of its own while any objective is still open.
- Organizations say ticket, worker and check-in interval everywhere, including
  error messages.
- Relative times such as "3 h ago" and run lengths such as "5m 3s" read the
  same way everywhere in the desktop app.

### Fixed

- Security: a sandboxed turn in a worktree can no longer write the
  repository's git hooks or config, and can write its shared `.git` folder
  only when that repository lists the worktree back; sandboxed cloud turns and
  workflow agent steps hide every private Second Brain on this computer; a
  clicked link asks about where it really leads before Raticode gets access;
  work a paired desktop sends always runs under the handed-over limits; the
  leftover temp file sweep can't be tricked into deleting folders outside
  `/tmp`.
- The app's third-party notices include the phone pairing packages its
  backend ships.
- Editing a ticket on the desktop no longer saves over a change made
  somewhere else to the same field. On the phone, a change made on the
  computer while the edit sheet is open is kept for the fields you didn't
  touch (phone).
- Triggers: a queued triggered run starts after a restart instead of being
  dropped; a trigger start that hits an error is tried again; file triggers
  watch a deleted, replaced or remounted folder again, look through it again
  after losing changes in a burst, read `**` like loops do, count each file
  once, and can't be stopped by a deeply nested folder; a fixed-time cron
  schedule runs once on the day clocks go back.
- Rem: a reply written as plain text shows as Rem's answer instead of "I
  couldn't read my own reply"; one bad task change no longer fails a whole
  reply; tasks no longer stop with "Too many active Rem turns" when more than
  8 run at once; Auto mode and phone alerts handle folder names with spaces.
- Workflows: long loops no longer slow down as they go; values containing
  `{{` or `}}` go in as they are; route conditions on untyped data compile and
  stop clearly when types don't fit; formatting keeps comments; command steps
  keep their error text past the 2 MB output limit; HTTP request steps treat
  header names the same in any case; workflow steps inside a sandboxed turn
  run; projects opened together and workflows created at the same moment keep
  each other's registrations.
- Rem's reports stay readable on the phone in dark mode (phone), and an HTML
  file with many unclosed style tags no longer freezes the phone's preview
  (phone). The phone's Help works on Android 8 and 9, and Rem's only project
  no longer shows level of effort buttons that always fail (phone).
- A failed run's reason on the phone no longer shows part of a folder path
  (phone), and a crash report issue doesn't name your account or home folder.
- A task you resumed stays yours when Rem follows up to unblock it, and one a
  workflow's message resumes isn't counted as resumed by you.
- A queued triggered run that failed to start once isn't lost at the next
  restart, and a route condition looking for a number in text is refused when
  the workflow is checked instead of stopping the run.
- The backend starts on a data folder whose network mount can't lock files;
  Help › Keyboard Shortcuts switches back to Keybindings; What's new shows
  after updating from 0.6.1; queued tests and builds still run when the user
  message bus can't be reached; agent tokens lose two write rules for
  addresses that don't exist.
- Settings and data files are all saved the same safe way, and Raticode works
  when a folder above its data folder is a symbolic link.
- One social post's error no longer stops the others or replaces the message
  of copies waiting for you.
- Old-run clean-up pauses when its settings file can't be read.

## 0.6.1 - 2026-11-26

Changes since the `v0.6.0` tag. Raticode Mobile 0.37.0 ships alongside it from
its own `mobile-v0.37.0` tag.

### Added

- Unsent messages in threads, a new thread and Rem's chat survive a restart,
  an update or a reload. Drafts stay on this computer, up to 20,000
  characters each and the 50 newest; attachments and screenshots don't.
- A desktop notification when a thread replies or fails, Rem replies, or Rem
  waits on your approval in a browser tab while the window isn't focused.
  Clicking it opens that thread, Rem's chat or the tab.
- Undo: the global board says what a move, cancel, resume or decline did and
  offers **Undo** where it can; project search shows each match next to its
  replacement and **Replace all** can be undone; the workflow graph undoes
  and redoes up to 50 edits (Mod+Z, Mod+Shift+Z), refusing when
  `workflow.rattish` changed since; and deleting a Second Brain collection,
  saved search, research job or workflow test case can be undone from the
  notice that follows. Notices with a button stay while you hover or focus
  them.
- **Start self-work** and **Stop self-work** in one button in Rem's side pane.
  Objectives list newest first with open ones on top, load 30 at a time, fold
  what earlier sessions finished into a **Stale** group, and open in place to
  show their **Done when**, how they were met and their full text.
- Tickets show their **Done when** finish line on the board and the phone,
  and ticket sheets show Rem's text formatted like chat, with a long
  description folded under **Show all**.
- A decision record read from the repository says which commit added it and
  who wrote it, instead of "You decided".
- Rem's tasks, chat and self-work use each app's default model and effort
  unless **Settings › Rem** names one, and Settings › Rem shows the app Rem
  really uses, marked "(not installed)" or "(turned off)" when it can't run.
  Rem's welcome says so too, with a button to that setting.
- Workflows: list and name/value fields such as headers, env, args and
  approvers are edited as rows, with an **Edit as JSON** switch; a node's run
  output reads as plain text with **Copy**, and each past activation opens its
  own output and error; failed runs show **Failed** and why they stopped in
  **Workflow runs** and the Studio's run lists; and Rattish warns when an
  environment variable or URL parameter name would be lowercased, and refuses
  a key repeated in one map.
- `Raticode rattish convert` and a **Convert to Rattish** notice for old TOML
  workflows left in the data folder.
- The command palette can go to every plugin in the activity rail.
- Every tab row and pick-one choice moves with the arrow keys and is a single
  Tab stop; the terminal, editor tab, project, Rem scope and Second Brain
  menus start on their first item and move with the arrow keys; and an opened
  ticket on the global board takes keyboard focus and gives it back.
- A brain whose folder is gone can be restored from its backup in place,
  keeping its settings, backups and Rem threads.
- The website asks for support with a Buy me a coffee banner on the home page
  and beside every docs page.

### Changed

- Raticode runs only Rattish workflows. The old TOML workflow engine, its
  `agent`, `runner`, `schedule` and `watch` command groups, its TOML-only
  workflow commands and its screens are removed; convert old files with
  `Raticode rattish convert`.
- Raticode asks before risky actions in its own dialog, with a button that
  names the action and **Keep as is** focused first, instead of the browser's
  confirm box.
- The toolbar's **Update** button is the only update prompt on the desktop;
  the separate yellow once-a-day update banner is gone.
- Organizations say "worker" instead of "employee", and "runs" instead of
  "executions", on the desktop, the phone and the website.
- Settings, Developer settings and the CLI's help say "data folder".
- A task another desktop hands over waits behind your own work here, one
  desktop can queue at most 10, and handed-over tasks and organization work a
  paired desktop sends run under self-work's unattended limits, without this
  computer's Second Brain.
- Self-work proposals that come back from a paired desktop always wait for
  your approval and name that desktop.
- Rem's own self-work objectives always have a finish line, and self-work
  shares its threads among all open objectives. An edited ticket or reworded
  objective has its objective link checked again before self-work starts it.
- A plan's answers go only to the work that rests on them, and to Rem's chat
  while the plan is open.
- The Second Brain view downloads only the passages that changed instead of
  the whole library after every change, and re-indexing writes only the
  documents that changed.
- An organization's **Block git push** setting also stops pushes from the
  swarms its workers delegate to, and organization workers on Codex can
  change Raticode's data folder only where their run needs to.

### Fixed

- A worker can no longer fake Raticode's own proving test: a proving test
  counts as passing only when the named test itself ran and passed, and a
  same-named test in another file can't pass for it. Organization exports are
  readable only by you. (These three fixes were left out of 0.6.0.)
- A replaced commit can no longer pass Raticode's check, and the project
  check tests the commit that lands, read from the project's repository,
  failing instead of running in the worker's folder.
- Every Rem chat request gets the private Second Brain and project checks;
  one-shot Codex and Claude Code chat requests used an older path that missed
  them.
- The CLI sends the owner token only to a backend that proves it holds it,
  and agent token commands refuse every agent turn the rest of the CLI
  refuses.
- Agent tokens can't ask for the Second Brain snapshot with every document's
  text, and files left out of search stay out of their document reads and
  report citations. A Memory folder that isn't a registered brain keeps the
  private brains inside it out of Rem's search and reads.
- Agent turns can lower a trigger's own cost, token and time limits but can
  no longer raise or remove them.
- A triggered run waiting for a usage limit resumes only if its saved record
  and inputs are unchanged.
- Files on a network share are refused before Raticode touches the disk when
  opened from another app or through desktop file actions.
- Post media is checked and copied from the same opened file, so it can't be
  swapped or grow in between, and report theme files are used only when their
  contents match their name.
- Custom cron schedules on Rem tasks and organization routines read weekdays
  the crontab way, schedules saved earlier keep their days, old weekend
  schedules such as `sat-sun` keep running, and one unreadable schedule no
  longer stops every other Rem task.
- A cached workflow step reuses its saved answer when a run gets a new copy
  of the same file or a new worktree of the same project.
- Checking, planning, running and bundling a workflow find a subflow's
  component the same way.
- A lone `=` or `!` in a workflow route condition and an empty `-` list item
  show an error instead of freezing or crashing the editor; graph route
  labels show the condition exactly as written; the workflow list shows real
  node and route counts; and a binding that can't find its value says which
  part missed, without showing any values.
- Loops over spreadsheet exports read Excel CSV files and say which file and
  line is wrong.
- `Raticode rattish start --wait` and `--follow` wait for a run that hasn't
  reached the run list yet, where they could report the run they had just
  started as not found.
- Related-meaning search no longer lets ONNX Runtime or Hugging Face send
  usage telemetry, even when the environment Raticode starts in turns it on.
  The privacy page now names Hugging Face as where its model downloads from.
- **Run preview**'s close button now has a name screen readers announce, and
  the dialog says **Run order** where it said "Execution order". A run
  setting left from the removed runner queue no longer applies.
- A workflow inspector field that can't be saved keeps what you typed and says
  why right under it, where it used to switch back to the saved value with only
  a passing notice in the toolbar. Escape or **Use saved value** puts the saved
  value back.
- A click outside **New ticket**, the post editor or a Second Brain dialog no
  longer throws away what you typed, and the New workflow dialog puts focus
  on **Name** again after **Import** was chosen.
- Edit > Undo with the graph showing undoes typing in the field you were in,
  not a graph edit.
- Alt+Left and Alt+Right go back and forward in a focused web page.
- "Start self-work now" starts self-work right away instead of only turning on
  the switch that waits 15 quiet minutes.
- Text sent to a managed task or put in by **Ask Rem** no longer comes back
  wrong after switching threads.
- An action that can't reach the backend says so in plain words instead of
  "Failed to fetch".
- The chat pane's confirm dialog keeps its see-through backdrop in the light
  theme, and the token chart's tooltip marks the piece under the pointer.
- Trigger, secret, worktree setup and shortcut requests with no handler get
  404 instead of a server error.
- Second Brain indexing and Library health match links through lookup tables
  instead of scanning every document per link, ignoring several health issues
  saves the brain once, and each archived thread's word list is kept in its own
  file so the archive index stays small.
- Document ZIP exports write one file at a time and name a file that is too
  big before reading anything.
- Raticode clears workers' leftover test files from memory-backed `/tmp` by
  itself, and test runs in a sandbox clean up after themselves.
- The phone bridge takes an organization worker only when another desktop's
  job is waiting.

## 0.6.0 - 2026-11-24

Changes since the `v0.5.5` tag. Raticode Mobile 0.36.0 ships alongside it from
its own `mobile-v0.36.0` tag.

### Added

- Several accounts for Claude Code, Codex and Grok. Each account is the app's
  own configuration folder, signed in once with the app's own login, and all
  stay signed in together. Add, rename, sign in, copy your setup and remove
  them under each app in **Settings > Providers** or with
  `Raticode provider account`. Raticode never reads or stores a sign-in, and
  never switches accounts by itself when one hits a limit.
- Choose the account for each kind of work: Rem's setting per provider
  (default sign-in, one account, or **Choose by usage**, which picks the
  account with the most room left), a thread's own **Account** menu under the
  model picker on the computer and the phone, and a separate choice for
  self-work. Grok accounts are compared by their monthly credits.
- Sign a Codex or Grok account in from the phone with a link and a one-time
  code, or with `Raticode provider account login --device-auth`. Claude Code
  accounts still sign in on the computer.
- **Settings > Usage** opens with a card per account: 5-hour and weekly
  meters, reset countdowns, sign-in state, a weekly pace chart that says
  whether the allowance lasts until the reset, and a **Rem uses next** badge.
  The phone's Usage page shows the same cards.
- Limit alerts on the computer and the phone when an account reaches 80% or
  95% of its 5-hour or weekly window, once per level per window. Change or
  turn them off in **Settings > Usage** or with `Raticode usage alerts`.
- **Tokens in Raticode** draws a stacked chart of tokens over time, by
  provider or by account, in each provider's brand color. Periods are 24h,
  7d, 30d, 3mo, 6mo, 1Y, 5Y, All or custom dates, on the computer, the phone
  and with `Raticode usage show --range`.
- **Cost at API prices** estimates what the period's tokens would have cost
  at each provider's public API list price, split into uncached input, cache
  reads, cache writes and output, with a dated price list. Models without a
  list price show as unknown, never $0.
- **Posts** (experimental and untested, so it may change; a Feature Preview,
  off by default, marked **Experimental** in the app and on the phone): Rem,
  tasks and workflows propose social posts, and nothing goes out until you
  approve the exact text. Raticode publishes to Discord, X, LinkedIn, a Facebook Page and
  YouTube at the scheduled time, and gives you drafts to paste for Patreon,
  Buy Me a Coffee and TikTok. It has templates, suggested posting times, and
  review and approval from the phone. X connects with the four API keys from
  X's developer console by default (no callback address), or with an OAuth 2.0
  token.
- Rem can drive Raticode (gecko) as well as Raticode (chromium), once you turn
  on **Let Rem use Raticode (gecko)** in Settings > Browser. Rem's Gecko tabs
  open in the background in their own signed-out container. While the setting
  is on, Firefox stops filling saved passwords as pages load, in your own
  Gecko tabs too; pick a saved login from the field's dropdown instead. You
  can share a Gecko tab with Rem, and Rem can now scroll and play, pause or
  seek media in every browser.
- Raticode can be your default web browser, on the computer and the phone.
  Links from other apps open in Raticode (chromium) or Raticode (gecko), as you
  choose in Settings. The phone also opens web pages, PDFs, pictures, video,
  sound, Markdown and text from other apps in a read-only viewer with no
  scripts.
- Rem's chat answers questions about Second Brain notes, a project's Git
  status, a task's runs, a board ticket and recent workflow runs itself,
  without starting a worker. A failed reply offers your message back to
  resend.
- **Make it a workflow** on a repeating Rem task that has passed twice drafts
  and tests a workflow that does the same job, compares the cost per run, and
  **Switch over** adds a trigger with the task's schedule and pauses the task.
  **Resume schedule** undoes it.
- Self-work **Objectives**: a checklist of session-wide goals in Rem's side
  pane that you can edit. While one is open, self-work only starts tickets
  that advance it and researches new ones when nothing on the board relates.
  Each research round starts from the last round's report and the commits
  since.
- A **Weekly allowance per day** cap for self-work in Settings > Rem: once
  self-work has used that share of the weekly allowance today, no new work
  starts until midnight. It counts per account.
- **Dismiss all** clears every Rem task update in one click, on the computer,
  the phone and with `Raticode rem runs acknowledge-all`. Questions and tasks
  on hold stay.
- **Settings > Rem > Commit messages > Remove Co-authored-by lines** (off by
  default) removes those lines from commits Raticode, its agents and the
  Source Control box make. Agents' own commits need Git 2.54 or later.
- **Ctrl+Shift+P** opens a command palette with every command and its key,
  and **Ctrl+P** quick-opens files, workflows, Rem threads and Settings
  sections (Cmd on a Mac).
- **Ask Rem** on a failed run, a Run Timeline row, a Problems entry or text
  selected in the terminal puts a short summary in Rem's message box without
  sending it. The phone's failed run cards offer it too.
- Workflow agent steps on Claude Code run in the same operating-system sandbox
  as Rem's unattended work. Shell writes stay in the step's working folder,
  its extra paths and a scratch folder for the run; credential folders are
  hidden; and the shell reaches only the hosts in the step's new `network`
  field (none by default, or `any`). Codex steps keep `workspace-write`, and
  triggered runs refuse a Codex profile with full access.
- Steps that can't be sandboxed (providers without one, native Windows, or
  the new `sandbox: off`) show **Runs unsandboxed** in preflight and the
  Triggers section, and adding a trigger asks you to confirm. Extra paths
  outside the project and `network: any` show as **Widens its sandbox**.
  Preflight stops a workflow whose steps need hosts their `network` field
  doesn't list, with the lines to add.
- Triggers run only a workflow version you approved. A trigger covers the
  workflow and the prompts, scripts, child workflows and MCP servers it uses.
  When any of them changes, triggered starts are skipped until you check
  **Review changes** and choose **Approve this version**, on the computer,
  the phone or with `Raticode rattish triggers approve`. Each covered file is
  checked again right before a triggered run uses it.
- Daily spending limits for triggered runs, per trigger and for the whole
  computer, on estimated cost, tokens or both. Runs you start yourself never
  count.
- Each trigger has a **Time limit**, 6 hours unless you change it, set to
  any length or none in the trigger's form or with
  `Raticode rattish triggers update ID --max-run-time 2h|none`. A triggered
  run that reaches it is stopped and its history entry shows as failed. The
  phone shows each trigger's limit.
- A triggered run stopped by a provider's usage limit waits for the limit to
  reset, then resumes without running the steps that passed again, up to 6
  waits. Its history entry, **Workflow runs** and the phone show **Waiting for
  usage limit**. Credit and spend-cap errors still fail at once. Turn it off
  per trigger with **Wait for a usage limit to reset** or
  `Raticode rattish triggers update ID --usage-limit fail`.
- Run a workflow from any app with a keyboard shortcut: **Add shortcut…** in
  a workflow's menu. A workflow with a text input opens a small Run sheet
  filled from the clipboard. Shortcuts run only the version you approved.
- Workflows can run in their own git worktree each time (`workspace:
  worktree`, **Run in a worktree**). The run page's **Changes** tab shows the
  patch, with **Land** and **Discard**. Agent steps in such a run can commit
  only to the run's branch.
- File inputs: choose a file on the computer, pass one from the CLI, or share
  one from the phone. Raticode copies it into the run folder and deletes it
  with the run.
- Deleting a workflow also removes its run worktrees waiting to be landed and
  their branches, and says how many first.
- Share a link, text or a file from any phone app into a workflow's Run sheet.
- **Run from here** in the Studio's node menu (and `--from` in the CLI) runs
  a workflow again from one step, reusing the unchanged steps before it.
  Approval steps ask again.
- Approval steps can offer named answers (2 to 8 options) and ask for a typed
  reply, on the computer, the phone and the CLI.
- A `read-web-page` node reads one web page as Markdown or plain text, with
  its title, links and final address. It refuses private and loopback
  addresses unless `network-allowlist` lists them, and with `render: auto` or
  `always` runs the page's JavaScript in an installed Chrome, Chromium or Edge
  under the same address check.
- An `mcp-tool` node calls one tool on a server from Rem's MCP server list
  without a model. Local servers run in the step's sandbox, get only the
  environment variables named for them, and keep a package cache that tool
  calls can't change. Approvals warn when a server's package isn't pinned to
  an exact version. `Raticode rem mcp tools` lists a server's tools.
- A **Summarize a link** starter summarizes a link you share from the phone or
  copy for a shortcut and sends the summary to your phone.
- **Try another model** on a workflow's test set, on the computer, the phone
  or with `Raticode rattish test --model`, compares both models case by case
  with their costs before you switch. **Use this model** (or `--use-model`)
  writes the new model into the step, and triggers ask for approval again.
- Preflight fails a retired Anthropic or OpenAI model and warns about one
  with a retirement date, naming the replacement. The Triggers section shows
  the same.
- Shell steps take `shell: bash`, and the starters use it, so they run on
  Windows with Git for Windows' bash.
- **Add node** opens a searchable picker of every node type, grouped by what
  it does, with descriptions and docs links. Tab on the graph opens it too.
- Rattish errors suggest the right name for a misspelled field, node type,
  provider or route target, and starters list what they need. The phone's
  Run button says what is missing.
- On the phone, the pairing QR scanner is rebuilt on Android's current camera
  library, with a close button and support for light-on-dark codes.
- Decisions: Rem brings each question with one recommended answer, remembers
  what you decide per project and never asks the same thing twice. Answer,
  change, ask again, forget or retire decisions in Rem's side pane or on the
  phone, open one to see who decided it, why, its evidence and its history,
  and ask Rem in chat to change one, which happens only after you press OK on
  a card showing the before and after.
- Design decisions can live as short records in a project's
  `.raticode/decisions` folder. Rem's checks fail work that breaks one, and
  self-work can't save, pull or start a ticket that would.
- Rem finds each project's check command and landing branch in its own files.
  Raticode then runs the decided check itself, in a sandbox with no network or
  credentials, on a fresh copy of the commit that lands, and runs a task's
  named proving test on the code before and after the change. Reviewers trust
  those runs over the worker's word.
- **Settings › Computers** lists every computer Rem can run work on, with its
  **Worker limit** (0 is Auto), its load and what its workers are doing, on
  the computer and the phone. **Where work runs** sets, for Rem and each
  organization, **Fill one computer, then the next**, **Spread evenly** or
  **Only computers I pick**. Every start waits, with the reason, when a
  computer is full, short of memory or busy, and your own Rem tasks go first.
  Waiting work suggests a paired desktop with room, and runs there only when
  you pick **Run there**.
- Self-work: **Pace to reset** starts new work only while an account is under
  a line that ends at the aim you set (1% to 100%) at the weekly reset; tell
  Rem when self-work is done, such as "stop when REM-205 to REM-212 are
  complete, but no later than midnight"; a guardrail retro proposes Guardrail
  tickets for failures that keep coming back and tracks whether its fixes held;
  and research proposes at most two careful refactors of a project's busiest
  files.
- Ask Rem to plan something with you: it asks its questions a few at a time
  and gives the work back as small tickets.
- Reviews list findings on two axes, the task and the project's standards, and
  only blockers and one should-fix send work back. **Usage** shows how often
  tickets pass review the first time, why failed tasks failed, how big each
  part of Rem's own prompts is, and how much of them came from the provider's
  cache.
- Rem's memories can have an end date and can belong to one project.
- Second Brain documents can carry a short summary that Rem reads first. Rem's
  search understands the Library's query syntax, pages through results, lifts
  recent documents a little, lists dated report series newest first, and can
  leave a folder out or list it after other results.
- Brain backups never rotate out the last good copy, keep one copy per recent
  week and month, work on FAT32 and exFAT drives, and stop at once when two
  file names differ only by letter case.
- Each organization worker can run as one of its provider's accounts, and
  workflow agent steps show which profiles are accounts and whether they are
  signed in. Worker runs and workflow steps record the version of the provider
  app they started with.
- Posts can sign in to YouTube, LinkedIn, Facebook Pages and X in your own
  browser, with no redirect website. X connects with the four API keys from its
  developer console by default.

### Changed

- **Settings > Providers** shows each coding app as one short row with its
  status and accounts, and folds local model servers and classification
  models under **For workflows only**. Each app's models are one checklist,
  **Show in model menus**, with search, which keeps the models you already
  hid. Opening Settings reuses provider checks from the last 5 minutes.
  Each account is one line with its name, status, plan and email and a ⋯
  menu for its other actions, each provider says which account Rem's work
  and self-work use with a **Change** link, and an app whose saved location
  is wrong keeps its own row with **App location** open to fix it.
- Offline dictation uses NVIDIA's Nemotron 3.5 model through sherpa-onnx,
  replacing Vosk, and handles languages other than English. Download it
  (about 475 MB) from **Settings > Devices > Speech recognition**. Raticode
  deletes the old Vosk model on the first start after the update, and nothing
  downloads on its own, so Linux dictation needs the new download.
- On Wayland, Raticode adds its dictation and screen shortcuts to KDE Plasma
  or through the desktop's shortcut portal by itself, instead of asking you
  to bind a command.
- When the computer changes networks, paired phones and computers keep
  reaching it without a restart. Settings > Devices shows the new address.
- Triggers saved before 0.6.0 get the 6-hour **Time limit**, so a triggered
  run that runs longer is now stopped. Set a longer limit or none with
  `Raticode rattish triggers update ID --max-run-time`.
- A start skipped or queued because the workflow is already running names
  that run and how long it has been running.
- Triggers saved before 0.6.0 approve their workflow as it is the first time
  0.6.0 checks them, so they keep running. Any later change needs **Approve
  this version**, unless you turn on the trigger's **Run edits without
  approval**.
- Unattended Claude Code runs (self-work, reviews and workflow agent steps)
  no longer load a project's own Claude Code settings, whose hooks ran
  outside the sandbox. They get the project's `CLAUDE.md` files as
  instructions instead.
- Local HTML previews run offline: they load nothing from the internet until
  you choose **Load remote content** for that file, and only a link you click
  leaves the preview.
- Rem's browser actions return once the page's main document has loaded,
  plus about 2 seconds, instead of waiting up to 30 seconds for every part.
- A workflow step that hits a usage limit no longer falls back to another
  account of the same provider; another provider or an API-key profile still
  works.
- The `anthropic-api` provider's default model is now `claude-sonnet-5-5`
  instead of the retired `claude-3-5-sonnet-latest`.
- With Auto mode on, tickets block only for what you must do yourself, and
  work filed under the wrong project moves to the right one and restarts.
- Organizations: a result sent back three times in a row waits for your own
  review, holding a worker mid-run parks its ticket instead of blocking it,
  and turning Auto mode off withdraws its open ticket requests.
- Excel `.xlsx` files are read with python-calamine, and a workbook that would
  inflate past 64 MB is refused before it is read.
- A workflow's run list and the clean-up after each run stay fast with
  thousands of kept runs, and Usage and Rem's task list stay fast as history
  grows.
- The setting for how many workers a computer runs at once is now called
  **Worker limit** everywhere and lives in **Settings › Computers**. Swarm
  turns and organization workers count toward it, and organizations show their
  real **Workers at once** cap instead of a fixed 8.
- Rem's chat lists only open tasks, tasks finished in the last day and recent
  threads, and looks the rest up when it needs them, so each reply sends far
  less. Its fixed rules travel as the system prompt, and its one-shot Claude
  Code calls use the five-minute cache.

### Fixed

- A workflow field whose text starts and ends with placeholders, such as
  `"{{link}}: {{reason}}"`, no longer fails the step as one invalid
  placeholder.
- Adding a field in the Studio no longer runs it into the next line, and a
  graph edit that turns a one-line route into a list keeps the file valid.
- Rem's Firefox tabs finish loading pages that contain frames.
- Ticket keys in Rem's chat tables show as a short link and stay inside their
  column, on the computer and the phone.
- On the phone, an address typed into a reopened Gecko tab is no longer
  replaced by the page the tab restored.
- Sandbox scratch folders left by stopped turns and crashed runs are removed.
- No agent can read or change the folders where Raticode keeps sign-ins and
  secrets: Claude Code and Codex deny them, and on Linux other providers and
  unsandboxed turns run in a bubblewrap mask that hides them. Agent tokens
  can't list provider accounts, and Claude Code's test-queue hook is no
  longer a file in the data folder another agent could rewrite.
- Raticode's own git commands no longer run hooks a repository's settings
  name, and a workflow step can't get its changes committed onto main by
  pointing its worktree there.
- Local HTML previews could read any file on the computer; now they read only
  their own folder. They also can't reach the internet through WebRTC or a
  script-opened page.
- Rem reads only page text a person could see, and page text, titles and
  dialog messages reach Rem marked as page content with a marker a page can't
  fake.
- Raticode's tool-server tokens no longer appear on Codex's command line.
- A run can no longer create `config.toml`, `.env` or `rules` in its own Codex
  account folder for later runs of that account to load, and agent tokens
  can't read the older Claude accounts address either.
- Rem, tasks, workflows and the CLI can attach post media only from a project
  open in Raticode, a file's type comes from its contents, and PNG and WebP
  pictures lose their location data like JPEGs.
- A web-page file from another app can't reopen itself, or a file beside it,
  with scripts on through its own links, and a preview's link to a folder
  asks before opening it as a project.
- Triggered runs that overlap can no longer pass a daily spending limit
  together: a running run counts as its whole cap until it finishes.
- With **Choose by usage**, self-work stops when every signed-in account is
  full instead of moving its runs to the default sign-in.
- The phone listener stays on the Wi-Fi address phones saved while the
  computer still has it, such as when Ethernet or a VPN takes over.
- Two dictations no longer decode on the offline model at the same time, and
  a model download that was interrupted no longer leaves about 1.2 GB behind.
- Account sign-ins stop when Raticode closes, and web page reading treats
  IPv6 forms that carry a private IPv4 address as private.
- On the phone, a refused request no longer hides approvals with options for
  the rest of the session, and the file viewer won't show Raticode's own
  cached files.
- The desktop app moves to Electron 45.4.1 and the phone's browser to the
  Firefox 160.0.1 engine, both for their newer browser security fixes.
- Private brains stay private when a cloud thread, task or organization opens
  their folder, and agent tokens can't read a brain with **Allow cloud
  processing** off.
- Copilot gets every prompt through its input instead of the command line,
  where other accounts on the computer could read it.
- A PDF that hangs or uses too much memory can no longer stall Second Brain
  indexing, and re-indexing keeps notes Rem saves while it runs.
- Raticode (gecko) closes Firefox when Rem's control connection fails or
  drops, so its control port is never left open.
- Project checks and workflow tool servers can no longer reach the system
  message bus or the name-lookup sockets, and a Facebook sign-in's callback
  can't be taken by another program listening on `[::1]`.
- A worker can't hide a commit from the decision check by making it without
  `git commit`, and a record file such a commit adds is never read in as your
  decision.
- Raticode's own check and proving test never run a worker's committed files
  outside the sandbox: a check copy makes only the worktree setup's links and
  copies, and the proving test uses the project's Python on both sides and
  refuses work that commits files under `.venv`. Stop also ends a check that
  runs again after the review.
- An organization ticket that runs through a swarm gives its worker to the
  swarm's turns instead of waiting for itself forever, and a swarm turn whose
  wait can't be saved gives its worker back.
- A private brain inside another brain's folder stays private, backups no
  longer fail when a file is saved or removed while they run, names that
  differ only in how accents are written count as twins, and site-local IPv6
  addresses count as local for web page reading.
- The packaged command line tool starts the background scheduler again
  (`Raticode schedule start` had reported success while it exited at once),
  and `schedule stop` never signals a process group or a program that reused
  the scheduler's old process ID.
- On Windows, checking whether a run, approval, backend or scheduler is still
  running no longer ends that process.
- After a backend crash the command line no longer sends the owner token to
  whatever program took the old port. A second headless backend on the same
  data folder is refused instead of taking over the first one's token, and a
  headless backend never prints the owner token.
- `serve --data-dir` keeps every setting in that folder, and `serve` and
  `tokens` honor `RATICODE_DATA_DIR`.
- Agent turns can't rotate or move a trigger's webhook, raise its budget,
  resume every trigger, or replace or remove MCP servers and skills you
  already trust (exit 5); adding new ones still works.
- Command line exports are readable only by you and never write through a
  symlink, and `rattish export` moves only the bundle it asked for. Provider
  sign-ins no longer get the Raticode API token or Jev key from your shell,
  and `agent create` and `edit` refuse a credential in `--env`.
- The older `workflow create --name` writes the name as plain text and never
  replaces an existing workflow file, and `workflow rm` names the log and
  agent-memory folders it deletes.
- On the phone, post links open only web addresses (a `file:` link crashed
  the app), **Run a workflow** refuses Raticode's own files, sign-in codes
  are marked sensitive on the clipboard, update checks keep running when the
  phone's clock is behind, and bad values from the computer or far-off dates
  no longer crash the Computers page, the Usage chart, the memory end-date
  picker or the ticket dialogs.

## 0.5.5 - 2026-11-15

Changes since the `v0.5.4` tag. Raticode Mobile 0.35.0 ships alongside it from
its own `mobile-v0.35.0` tag.

### Added

- Raticode checks for updates on startup and every 10 minutes, on the desktop
  and the phone, and reminds you at most once a day. The phone can update
  itself: **Update Raticode** downloads the signed APK, checks its hash,
  version and signing key, then hands it to Android's installer. Copies from
  Google Play update through Play.
- Projects can commit `.raticode/worktree-setup.json` with commands and files
  to link or copy. Rem, Organizations and Swarms run it in every new worktree
  once you approve it for the project. Approval covers the setup file's text,
  not the package scripts or setup scripts its commands run.
- Ticket sheets show a branch's full patch. Line comments go back to the
  worker, and **Accept** lands the branch after a clean-merge check; only you
  can press it.
- Every ticket shows its token usage, and self-work can stop at a token limit
  per session or per day, or at a provider rate-limit percentage. You can let
  self-work approve the Backlog tickets it proposes (off by default, and only
  you can turn it on).
- Board filters stay set on the Global board and each organization's board,
  on the desktop and the phone, after leaving the page or restarting.
- Second Brain backs up each brain on a schedule to a folder outside it,
  verifies every copy and keeps the last few. Revised reports are grouped into
  families, older copies can be marked replaced, report links survive moving
  the brain, and Library health lists and repairs dead links. Opened brains
  are made private to your account.
- Pop the Browser out into its own window, on another screen if you like, and
  bring it back. Every tab keeps running while it moves.
- Dictate to Rem from any app with a system-wide shortcut (Ctrl+Alt+Space,
  opt-in in Settings > Devices).
- Show Rem a screen or window you pick, for one message, only when you ask
  (opt-in in Settings > Devices). The picture is kept in memory for that one
  reply.
- Workflows can ask Jev yes/no and multiple-choice questions and branch on the
  answer with the new `jev` node. The Jev key lives only in the system
  keychain.
- Test sets for workflows: `Raticode rattish test` and a Tests tab in Studio
  run input cases and check each result.
- Delete a thread's conversation archive copy for good, and optionally purge
  archive copies of deleted threads after 7, 30 or 90 days.
- Unattended Claude Code work (self-work and reviews) runs in an
  operating-system sandbox and is blocked, before any tokens are spent, when
  the sandbox can't start.
- raticode.dev publishes a security.txt, and every contact address is now
  support@raticode.dev.
- Five starter workflows ship with the app (summarize new files, a daily
  report, a webhook approval gate, a test-and-fix loop and a conditional
  notification), plus a Jev demo. Start a new workflow from one in the Studio
  or with `Raticode rattish create --from`.
- Workflow secrets can be saved in the system keychain from **Workflow
  settings > Secrets** or `Raticode rattish secrets`, and values are never
  shown. `secret["NAME"]` reads the keychain first, then the environment
  variable, so existing setups keep working.
- Headless servers without a keychain can read the Jev key, Organizations and
  webhook secrets, usage credentials and workflow secrets from a read-only
  folder of owner-only files (`serve --headless --secrets-dir`, or systemd
  credentials). Agents can't see that folder.
- Every workflow run shows its tokens and estimated cost per run and per step,
  and a workflow can cap a run with `max-tokens` and `max-cost-usd`. Claude
  Code steps get a spending cap from what is left of the budget.
- Agent and LLM task steps can list fallback providers to switch to when
  their provider is rate-limited, out of allowance, overloaded, signed out or
  not installed.
- Agent steps can use a model server you run yourself, such as Ollama, through
  a local model server profile, with no API key and $0 recorded cost.
- LLM task and Jev steps can reuse a saved answer for a set time with
  `cache: 7d`, and **Clear cache** or `Raticode rattish cache clear` empties
  it.
- One **Workflow runs** view lists every workflow's runs with how each
  started, status, cost and filters, on the desktop, with
  `Raticode rattish runs --all` and on the phone.
- Runs started with inputs or by a trigger can be resumed, and a run can be
  run again with the same inputs, on the desktop, the phone and the command
  line. Password inputs are never saved and are asked for again.
- Old Rattish runs are cleaned up after every run using each workflow's saved
  retention settings, and `Raticode rattish prune` previews or deletes them.
  Running runs, runs waiting on an approval and runs being resumed are never
  removed.
- **Pause all triggers** on the desktop, the phone and the command line, and
  turn single triggers on or off from the phone. Each trigger keeps its own
  setting.
- **Stop** reaches runs the background trigger scheduler started, from the
  app, the phone or `Raticode rattish stop`, even with no backend running.
- Workflows can send a message to your paired phone with the notification
  node's `channel: phone`. Messages are grouped by workflow, buzz once per
  sync, and a single run can't flood the phone.
- The phone can run workflows that take inputs, with a form like the
  desktop's, and resume a failed run from the failed step.
- Rem's database is backed up at startup and daily (3 verified copies kept)
  and restored automatically when it's damaged; the damaged files are moved
  aside, never deleted. `Raticode rem restore-db` restores a chosen copy.
- Board tickets can wait for other tickets, and self-work leaves a waiting
  ticket alone until those are done.
- Opening a project lists every `workflow.rattish` in it at any depth, such
  as Raticode's own starters, not only those in `.raticode`. Each shows its
  folder, and `Raticode rattish list --project` does the same from the command
  line.

### Changed

- Organizations are easier to start: a name is enough, a Get started
  checklist leads the way, and Start says why nothing could run. Runs that
  fail on a passing provider problem retry by themselves, Auto mode reviews
  stuck tickets, and quitting Raticode mid-run parks the ticket instead of
  cancelling it. Rem needs your approval before it gives workers a Second
  Brain folder.
- Your own tasks pause exactly one self-work task each, lowest priority first,
  and paused work resumes as soon as a thread is free. Self-work keeps
  researching in rounds during long sessions.
- Raticode commands start about three times faster.
- Rem's desktop chat opens with its newest 200 messages and loads older ones
  on request, so a long chat stays fast.
- Organization workers get the organization's project folders from the start
  and keep running after Raticode restarts, and a crash or provider outage no
  longer stalls their check-ins.
- The workflow list loads about 8 times faster, and an unchanged
  Organizations tab costs almost nothing to refresh.

### Fixed

- The phone app no longer crashes when a Firefox extension updates its toolbar
  and page buttons (a crash in Raticode Mobile 0.34.0).
- Desktop dictation keeps capitals and punctuation right where tidied rounds
  join.
- Second Brain no longer rebuilds the whole library every 2.5 seconds while
  nothing has changed.
- A finished task no longer ends blocked when another job deletes a temporary
  file during its review, and stuck tickets Rem still has to look at no longer
  count as needing you.
- Unattended runs no longer leave empty placeholder files in your project.
- Workflow approvals decided while a run waits are no longer lost, a run left
  behind by a restart no longer looks alive when its process number is reused
  (now on Windows too), webhook bodies a run can't store get a clear 400, and
  impossible cron dates are refused when saved.
- Project files in Rem and organization worktrees no longer show up as fake
  workflows.
- A workflow file read for the first time since it was saved no longer goes
  missing from the Workflows list as "changed during discovery".
- Board cards stay inside their own column, and an opened task's long text,
  paths and buttons wrap inside the task sheet.

## 0.5.4 - 2026-11-12

Changes since the `v0.5.3` tag. Raticode Mobile 0.34.0 ships alongside it as
the first signed Android APK, released from its own `mobile-v0.34.0` tag.

### Added

- The website offers the signed Raticode Mobile APK for direct download, with
  its version, checksums, signing certificate fingerprint, the Android 10
  requirement and install steps. Android visitors get **Download for Android**
  as the main button. The site goes live only once the APK release is public,
  so it never links a missing file.
- Rem tasks can be paused and resumed in the same thread from the desktop, the
  phone, chat and the CLI, keeping the run, its session and its worktree.
  Self-work pauses to make room for work you start and picks up again after.
  Telling Rem "turn on self-work" or "stop self-work" changes the real setting.
- Self-work windows: tell Rem "enable self-work until 7 PM tonight", "from
  11 PM to 7 AM" or "until running tasks finish", and get one report of what
  it did when the window ends. One-time tasks can wait for a clock time, for
  everything running to finish, or for the window's end.
- Rem workers can sleep through long outside waits such as CI, freeing their
  slot and waking in the same thread. Sleeping tasks show a moon, what they
  wait for and the next check, with **Wake now** on the desktop, phone and CLI.
- Organizations: workers pull approved Backlog tickets into To do when they run
  out of work (on by default, with a setting); **Approve all** handles every
  waiting Rem request in one click on the computer and the phone; and an
  opt-in **Auto mode** lets Rem decide requests, stopping only for danger it
  can't make safe or for what only you can do. Telling Rem in chat to approve
  requests counts as your approval.
- Your paired phone is trusted like you. Every phone request is checked with
  fixed rules before Rem sees it, and a request for credentials or credential
  files, or one that looks like a payload, locks the phone until you choose
  **Unlock** in Settings > Devices. Screenshots, attachments and shared screens
  are never checked.
- On the phone, long text pasted or spoken to Rem goes as an attached text
  file instead of hitting the 4,000-character limit.

### Changed

- Mac updates wait for macOS to accept the new app's signature before Raticode
  stops its backend and restarts. The button reads **Verifying update** in
  between, a rejected update leaves Raticode running and says why, and update
  errors name their cause. A copy running from the DMG or a read-only location
  offers the Mac installer and explains how to fix it. 0.5.3 updates itself to
  0.5.4 with 0.5.3's own flow; this safer flow runs from 0.5.4 onward.
- The Browser tab bar groups each browser's tabs with a **+** after each group,
  drops the tab-list dropdown, and menus over a Raticode (gecko) tab no longer
  blank the page.
- Rem no longer asks before pressing Enter or other keys in a browser tab;
  clicks on submit, Send, Delete and similar buttons still ask. Rem judges
  your okay in chat without magic words.
- Releases wait for the owner's approval in GitHub before anything is
  published, for the desktop, the phone app and the AUR packages.
- The website and docs are easier to read, with real screenshots of the app.
- The website's address is now [raticode.dev](https://raticode.dev/). Package
  homepages, the README and the phone app's privacy policy link point there,
  old `/Raticode/` addresses forward to the same page, and an unknown address
  shows a page of links back into the docs.

### Fixed

- The Linux `.deb` and `.rpm` packages no longer install files that other
  accounts on the computer can change. 0.5.3 shipped the app's main program
  writable by everyone; see Installation for the one-line fix for 0.5.3.
- Security fixes from a static review of the desktop, backend and phone app:
  local file reads, leaked tokens, hidden data sends, workflow bundles that
  could install scripts other accounts can rewrite or replace Raticode's own
  settings, shell steps that looped data could steer, git hooks and filters a
  repository could plant in Raticode's own git commands, pairing attempts used
  up by someone who never saw the QR code, and page, file and dialog tricks
  against the phone app.
- Browser tabs that stopped while you were away reload by themselves.
- Desktop dictation keeps tidied text and adds new speech after it instead of
  rewriting it.
- Ticket conversations show each comment once, and a long Rem summary no
  longer throws away its task update.
- Ctrl+C in a terminal running `npm run electron:dev` no longer floods the
  screen with error popups.
- On the phone: videos in the built-in browsers go truly full screen in
  landscape, typing into a page keeps the field above the keyboard, Rem's chat
  keeps the message box on the keyboard, a Raticode (gecko) extension's
  **Open** shows its popup, and the Gecko browser gets the engine security
  fixes from Firefox 160.

## 0.5.3 - 2026-11-11

Changes since the `v0.5.2` tag.

### Added

- The Mac app and its DMG are signed with Raticode's Apple Developer ID,
  notarized by Apple and stapled, so they open without a Privacy & Security
  exception. Copies of 0.5.2 or earlier can't update themselves to a signed
  release: install this one by hand once (quit Raticode, open the DMG and drag
  Raticode into Applications). Your projects, settings and conversations stay.
  After that, Mac updates install themselves.
- Workflows can start on their own with triggers: a cron schedule, file
  changes in a folder, or a local webhook that a program on this computer
  calls with its own token. Triggers belong to the computer, not the workflow
  file. Set them in the workflow's **Triggers** section or with
  `Raticode rattish triggers`, and turn on **Start at login** so they keep
  firing after a reboot.
- `Raticode serve --headless` runs the backend without the desktop window, on
  this computer only, with its token in private files that are never printed.
  `Raticode api` and the new resource commands let scripts use Rem's chat,
  tasks and memories, the global board, workflows and their approvals,
  Organizations, swarms, Second Brain, providers and usage, with stable JSON
  results and exit codes.
- Agent tokens: `Raticode tokens create` makes a limited token for a script, a
  CI job or an agent. It can read most things, but it can't act as you: no
  consent decisions, Rem settings, pairing, workflow runs or the owner token.
- **Browser** is its own plugin with one tab bar for every browser. The
  built-in browsers are now called Raticode (chromium) and Raticode (gecko),
  and each tab names its browser.
- **Let this phone wake this computer** in Paired devices shows **Wake
  computer** on the phone, which sends a Wake-on-LAN signal to a Linux
  computer on the same Wi-Fi.
- Rem's chat sends attached screenshots and pictures to the model when it runs
  on Claude Code (any Claude model), Codex, Cursor, Copilot or OpenCode. Before,
  Rem only saw the file's name. When it can't see an image, it says why.
- A Rem task can start after other tasks: say "after the audit finishes, start
  four fix threads", or pick tasks under **Start after**. It waits, then starts
  by itself once they all succeed, told what they found. If one fails, is
  stopped or deleted, it goes on hold with the reason, and you can retry that
  task or start it now. When the follow-up depends on the findings, Rem keeps
  your request and answers it once the first task is done. Waiting tasks show
  on the computer, the phone and the CLI (`rem tasks create --after`).
- Organization workers run like small Rems: blocked tickets first, then To do,
  then proposals in Backlog that fit the current focus, with an hourly check-in
  when idle. A worker you gave projects to stays inside them for everything,
  hands a ticket on only within its organization and with a reason, and can't
  change organizations, swarms, workers, schedules or limits.
- Organizations have a work schedule: named focus blocks that repeat daily,
  weekly, monthly or quarterly, such as feature work by day, hardening in the
  evening and a nightly release. Workers favor tickets that fit the current
  block, and a block change never stops running work. Edit it on the computer
  or the phone; existing organizations have none until you save one.
- Raticode Mobile now lives in this repository under `mobile/android`, with its
  full history. A change to the desktop and phone protocol is one commit, the
  phone's interoperability tests run against the desktop code beside it, and
  each app's checks and releases run only for that app's changes.
- A Kanban board shows Rem's tickets beside every organization's. Rem can add
  and assign tickets for itself or an organization when asked. After 15
  minutes without a prompt Rem fills the threads you allow: to-dos first,
  then, if you turn it on, the highest-impact backlog tickets, leaving out
  ones that no longer make sense. Spare threads research new tickets that wait
  in the backlog until you approve them into To do. The board shows what Rem
  is working on, and a running report of what it added and did waits for you
  on the desktop and phone.
- The Kanban board has People: Rem and every organization worker appear like
  users in ticket software, and you assign each to projects. Working on their
  own, they stay inside those projects; with none assigned they don't work on
  their own. Work you ask Rem for directly isn't limited.
- The phone can browse the projects open in Raticode and open their files:
  code and text with highlighting, Markdown, HTML and SVG previews, PDFs,
  pictures, video and sound. It only reads, files that may hold passwords stay
  on the computer, and files over 10 MB can't be downloaded to the phone. It is
  part of **Use Raticode from this phone** in Paired devices.
- Google Chrome can be the web browser (Settings > Browser). Raticode runs
  Chrome without a window in its own profile and shows its pages in tabs; Rem
  can use it too. Chrome's own settings, extensions, Chrome Sync and Google
  sign-in open in a regular Chrome window on that profile.
- Microsoft Edge can be the web browser too, on the same engine as Chrome, in
  its own Edge profile. Microsoft and Google sign-in, Edge settings,
  extensions, Edge Add-ons, sync and import open in a regular Edge window on
  that profile, and the phone can switch the computer to Edge.

### Changed

- The landing check that holds a Rem task until its branch reaches local `dev`
  now applies only under a worktree skill whose description says its branches
  land on `dev`. A general worktree skill in a repository with a `dev` branch
  no longer turns it on.
- The website deploys to GitHub Pages from `main` once its checks pass, and
  gains privacy and support pages.
- The Arch packages are ready for the AUR as `raticode-bin` (desktop) and
  `raticode-cli-bin` (command line). They carry the real 0.5.2 checksums, a 0BSD
  package license and a real maintainer, and a release workflow can refresh and
  push them after each release once an AUR key is added. They are not published yet.
- A desktop app installed by pacman no longer tries to update itself. Its update
  button says to update with pacman, for example `yay -Syu`.
- Source control opens to History each time you open it, showing the commits
  without waiting for the worktree list. Changes and Branches are a tab away.

### Fixed

- A finished Rem task no longer shows **Plan** or slips back to an earlier
  state, on the desktop or the phone.
- Agents running inside Raticode can no longer act with your authority through
  the CLI or a limited token, and agent tokens can no longer read Rem's tool
  server list, whose addresses can carry keys.
- Webhook trigger tokens no longer have to go on the command line.
- When a webhook or file trigger starts a workflow, its Rem prompt nodes tell
  Rem that the text may come from someone else, so Rem doesn't start work
  because the incoming text asks for it. The log warns when such a prompt may
  start work.
- Rem won't open projects in, or send files from, macOS keychains and
  browser profiles, Windows saved credentials and browser profiles, or Edge,
  Vivaldi and Opera profiles on Linux, as it already didn't for Chrome,
  Firefox and SSH keys.
- When the offline speech model can't download, the log names the error type,
  such as a certificate failure, on every Python version.
- Music playing in a Firefox, Chrome or Edge tab no longer stops when the tab
  sits in the background: those tabs now say when they play sound, so they show
  the speaker (with its mute) and stay loaded like Raticode's own tabs instead
  of pausing after 30 minutes to free memory.
- Rem can no longer click past Firefox's certificate warning ("Accept the Risk
  and Continue") or its other error pages, in its own tabs or tabs you shared,
  matching Chrome, Edge and Raticode's own tabs. You can still decide in your
  own tab.

- Clicking **File explorer** in the activity bar always brings your open files
  and browser tabs back into view, even when it is already selected, so it's
  the quick way back to a page from Rem's chat, Second Brain, a swarm or an
  organization. Tabs stay open as they were, and pages aren't reloaded. Other
  plugins still change only the sidebar.
- Writing in one of Rem's work threads after it ended, stopped or failed, or
  steering it while it runs, no longer adds a "Please continue with the user's
  latest instruction." message from Rem: the worker answers your message as
  written. The thread now labels each instruction **Rem** or **You**, on the
  desktop and in the phone's work-thread view, and Rem can tell them apart
  when it reads the thread. The worker still receives both as user messages.
- Failures that used to vanish now appear in Settings > Developer: unexpected
  errors in the desktop's API (which also now return an error instead of no
  answer), Rem requests and worker turns that fail, phone requests to Rem,
  Second Brain and swarm background work, generation and chat jobs, workflow
  runs, provider CLIs that can't start, updater errors, git commands that fail
  for reasons other than "not a repository", and startup failures shown only
  in the error window.
- Routine events no longer look like problems: `uv`'s startup output, path
  access renewals, retried model replies, user mistakes in requests, terminals
  that already closed, cancelled requests and clean page exits are info or
  debug. Background loops log a lasting failure once and say when it recovers.
- A damaged browser history, bookmarks, sites or downloads file is kept aside
  instead of being overwritten with an empty one.
- Rem's logs no longer quote the model's raw reply.
- Organizations safeguards: workers, Rem and routines can no longer set the
  fields Raticode keeps for itself, such as a ticket's worktree, which could
  have given a run a writable folder outside its project. A rerun needs a new
  review, workers can't lift or reword blocks set by you, Rem or a reviewer,
  and work created during a run keeps that run's review rules and delegation
  depth.
- Rem now asks before changing the work a routine creates, changing who a
  worker reports to, or pointing a tool server at a different command, and a
  request to start an organization names its risky settings.
- Organization runs that hit their time limit say so. A stop that arrives
  just after a run finished no longer reruns it, a result the worker already
  set survives a failing run, and reaching the monthly run limit lets running
  work finish before pausing. Work stopped at closing time goes first when
  hours open, and a worker's pull no longer skips a ticket's start date.
- Routines create their tickets on time while every worker is busy or hours
  are closed. Each worker keeps one check-in ticket instead of adding a new
  one every time.
- The shared repository only merges into `main`, keeps a ticket's checkout
  while its run is still stopping, and keeps the record when finishing fails.
- On the Organizations board, Done work dragged to Backlog reopens straight
  into Backlog, Undo after moving a ticket to In progress works, and Review
  work goes back through Request changes. Editing a ticket, plan item, note,
  worker or working hours no longer overwrites changes made elsewhere, linking
  a note keeps the plan's approval, and a removed worker's tickets can be
  reassigned or cancelled.

## 0.5.2 - 2026-11-06

Changes since the `v0.5.1` tag.

### Changed

- The command line tool is now `Raticode` instead of `gof`. Change scripts,
  scheduled jobs and aliases that call `gof`. The standalone downloads are now
  `raticode-cli-linux-x64`, `raticode-cli-macos-arm64` and
  `raticode-cli-windows-x64.exe`, and the Linux packages are `raticode-cli`,
  which replace the earlier Linux CLI package on upgrade. The Windows installer adds the
  same folder to your PATH, which now holds `Raticode.exe`. Rem's helper copy
  of the CLI is renamed when the app starts, and the old copy is removed.
  Workflows, schedules, settings and other saved data are unchanged.
- The Python package is now `raticode`, so optional spreadsheet support
  installs with `pip install 'raticode[xlsx]'`. The Arch packages are
  `raticode-cli` and `raticode-desktop`.
- Documentation uses the Raticode name throughout.
- Source control History shows each commit's added and removed lines right
  after its ID, on the same line as the author and time, so you no longer open
  a commit to see them. Binary files show as a count, merges count against
  their first parent, and a commit without line counts shows none rather than
  +0. When the panel is too narrow for one line, the ID and its counts move to
  the next line together.

### Added

- Organizations open on five tabs: Organization, Projects, Issues, Workers and
  Knowledge. Write a one-line mission and organization milestones; give each
  project milestones that contain epics; run tickets on a board with keys such
  as `STU-12`; edit each worker's persona and responsibilities on an org chart;
  and keep shared decisions, specs and findings in a knowledge graph that links
  to tickets. Click anything to see its links in a side sheet, or press Ctrl K
  to find it.
- Every ticket shows evidence you can check. Runs post short claims backed by a
  project check, a quote from a note, a commit or a file. Raticode checks quotes,
  commits and files itself. Project checks run when you press Run checks on the
  ticket, or after every run if the project allows it. Raticode flags failed
  checks and changed sources. If a claim doesn't hold up, accepting the ticket
  asks you to confirm.
- Organization knowledge can include notes from the Second Brain and can be
  saved back to it. Raticode records which notes each run read.
- Organization details open in the main area with a back control at the top
  left, and Escape returns to the list. The org chart drags and zooms (Ctrl with
  the wheel or with + and −), the Issues board scrolls sideways, and folders are
  added and removed from the Projects tab. Workers can be removed.
- Workers can be limited to creating, editing, moving or cancelling tickets in
  chosen projects. Raticode enforces this on every ticket action a worker takes.
- Each organization can keep a shared Git repository for its knowledge,
  decisions and notes. Runs change it on their own branch, and accepting the
  ticket merges the changes.
- Waiting Organizations tickets say why they haven't started, such as no worker
  assigned, the organization paused, a cancelled dependency or the worker busy
  with another ticket. Old low-priority tickets no longer jump ahead of critical
  ones, and tickets in a cancelled epic or milestone wait instead of running.
- Only you or Rem can schedule recurring Organizations tickets, at least 15
  minutes apart. Rem needs your approval, as for routines.
- Organizations have working hours. Choose 24/7, or weekly hours in a time
  zone, including overnight hours such as 22:00 to 06:00. Outside them nothing
  starts and check-ins wait. At closing time, running work either stops and
  runs first when hours open, or finishes; you choose. The header shows when
  hours open or close. An organization can also keep running after Raticode
  restarts instead of pausing. Rem needs your approval to widen the hours or
  turn that on.
- Workers can plan ahead and pick what's next. Moving a ticket to In progress,
  on the board, from Start next or by a worker, puts it first in its worker's
  queue, and it starts as soon as the worker is free. Workers can also take an
  unassigned ticket for themselves. Their ticket permissions still apply. The
  board's Running column is now called In progress.
- Worker check-ins (heartbeats) close themselves when they finish, so the next
  one comes on time instead of waiting in Review. A failed check-in is
  replaced, up to three times in a row. After that, check-ins stop and Needs
  you says why, with a Resume check-ins button. Set how often each worker
  checks in from its details.
- Workflows can talk to Rem. A Rem prompt node sends a message to Rem's chat
  and passes Rem's reply to the next steps; the message shows as coming from
  the workflow. Unless you turn on Allow actions, Rem only answers it and won't
  start, change, remember or send anything for the workflow. A Rem task node
  runs one of Rem's existing tasks, as its Run button does, and waits for the
  result, so a workflow can run tasks one after another and hand each task's
  result to the next. A task that fails, is stopped or is deleted fails its
  node with the reason, and stopping the workflow stops the task it started.

## 0.5.1 - 2026-11-05

Changes since the `v0.5.0` tag.

### Added

- Files attached in Rem's chat show on the phone whichever device sent them.
  Pictures and videos attached in the desktop window load on the phone by
  themselves and other files download when tapped; files the phone sent come
  back from the computer after the phone's own copy is gone. A file deleted on
  the computer, or a phone that isn't connected, is shown as such. Needs phone
  version 0.18.0.
- In Source Control, the target branch for a merge or rebase is a list you can
  type in to search. It shows recommended branches first, then local branches,
  then remote branches such as `origin/main`, each in alphabetical order. A
  branch can now be rebased onto a remote branch, so right-clicking a branch
  and choosing Rebase can target `origin/main`. Merges still only go into
  local branches.
- Asking Rem to link a file ("link me the video") gives a link you can click
  instead of trying to send the file, so it no longer refuses with a warning
  about passwords. Asking Rem to send a file works as before.
- Full file paths in Rem's desktop chat are links you can click, including
  paths with spaces. Raticode finds them by checking which files exist; no
  model is involved.
- Files you attach in Rem's chat or a thread show a thumbnail or a file-type
  tile instead of just their name, before and after sending, on the desktop and
  the phone. Click or tap one to preview it: pictures and videos open large,
  text and code show as text, and other files open in their app.
- Reply to any message in Rem's chat, yours or Rem's, on the desktop and the
  phone. The message box shows which message you're replying to, and the sent
  message shows it above your words; click or tap it to scroll back to it. Rem
  reads the whole message you replied to, however far back it is, along with
  its task when it has one, so "continue" on an older task's update continues
  that task. A reply to a message that is no longer in the chat says so. Reply
  replaces **Ask about this**, which pasted a quote into the message box.
- Long messages in Rem's chat fold to a preview about a third of the screen
  tall, with **Show more** to read the rest and **Show less** to fold it again,
  on the desktop and the phone. Only messages at least half again as tall as
  the preview fold. Rem's newest message opens in full; older long replies and
  long messages you sent, such as pasted logs, start folded. Files, cards,
  Reply and Copy stay visible, and copy, find and screen readers still get the
  whole message.
- **Tidy voice messages** (Settings > Rem, off by default). After you dictate in
  the message box or in voice mode on the phone, a fast model adds punctuation,
  drops filler words and fixes misheard names using Rem's chat, and your words
  appear only once that is done, ready to edit. There is no undo; edit the
  words directly. The first choice follows your default provider: Claude Haiku
  5.5 for Claude Code (needs Claude Code 2.1.293 or later; run `claude update`),
  GPT-6 Luna for Codex, Qwen 3.8 Flash for OpenCode, and the fastest listed
  model elsewhere. If tidying is off, unavailable, slower than 15 seconds or
  changes too much, the words appear as heard with a note saying why.
- The desktop microphone works like voice mode on the phone. The same dotted
  line rises with your voice while you talk. Choose how it listens under
  Settings > Devices > Dictation: **Press to start and stop** (the default),
  where you press the mic once to start and again to stop, or **Hold to talk**,
  where it listens only while you hold the mic. Either way, stopping goes
  straight on to your words; there is no Done step. The words wait in the
  message box for you to edit and send. For hands-free use, turn on **Send
  after dictation** in the same place to send them as soon as they're ready;
  words that couldn't be tidied still wait for you. In Press to start and stop,
  Enter also stops, a long silence stops on its own, and clicking the line
  pauses and resumes. Words already in the box and words heard before a pause
  stay. **Discard** drops only what you just said. With **Tidy voice messages**
  on, your words stay hidden until the tidying model has finished, which starts
  as soon as you stop.
- Dictation uses the speech recognizer built into the operating system, on the
  computer: Apple's on-device recognizer on macOS, which asks once for speech
  recognition permission, and the offline recognizer behind Windows speech
  recognition on Windows. Linux has no built-in recognizer, so it keeps
  Raticode's offline model. Settings > Devices > Speech recognition shows
  whether the system recognizer is ready, says why when it isn't, and lets you
  choose Raticode's offline model instead. If the system recognizer refuses
  while you talk, the offline model takes over, if it's installed, and nothing
  you said is lost.
- Press Ctrl+Alt+V (Command+Option+V on a Mac) to dictate while Raticode is
  in front. It starts in the message box you're using, or opens Rem's chat and
  starts there. In Press to start and stop, press it again, or Enter, to stop;
  in Hold to talk, hold it while you speak and let go to stop. While you
  dictate, Space pauses and resumes (Press to start and stop only), and Esc
  discards only what you just said. The mic button's tooltip and the hint under
  the message box show the keys, and **View > Dictate a Message** starts and
  stops dictation in either mode. Change or clear the shortcut under Settings >
  Keybindings. On keyboards where AltGr+V types a character, such as
  Hungarian, AltGr+V still types it.

### Changed

- Update Typer to 0.27.3, APScheduler to 3.11.3, pydantic-settings to 2.16.1,
  cryptography to 50.0.2, bibtexparser to 2.1.0, electron-builder to 26.18.0,
  PostCSS to 8.5.32, `actions/checkout` to 7.0.1 and
  `actions/download-artifact` to 8.0.2. Second Brain's BibTeX import and export
  keep working the same way on bibtexparser 2, including field names in any
  case and repeated citation keys. bibtexparser 2 is MIT-licensed and adds
  pylatexenc (MIT).
- Build the desktop window with Vite 8.3.5 and `@vitejs/plugin-react` 6.1.2,
  which needs Vite 8. Startup still loads only the app's own code and React;
  markdown support and the code editor load when first used, as before.

### Fixed

- Full file paths in Rem's chat on the phone are links, including paths with
  spaces and paths written as code, and tapping one downloads and opens the file.
  The desktop tells the phone which paths name real files; every file check still
  applies when one is tapped.
- Stopping dictation, or letting go of the mic in Hold to talk, no longer cuts
  off the end of the last word: the last fraction of a second of audio still on
  its way is now heard before the microphone closes. With **Tidy voice
  messages** on, a pause in speaking now tidies the words so far as intended;
  before, the steady stream of audio kept postponing it.
- With **Tidy voice messages** on, a long dictation is tidied as you go instead
  of in one block when you stop: once at least 15 new words and 5 seconds since
  the last round have passed, and at every two-second pause. The tidied words
  show in the message box while it keeps listening, and each round re-tidies
  the whole dictation, so a sentence cut in half is mended. When you stop, a
  round that already covers everything is used at once. A round that fails
  changes nothing on screen and isn't retried until you say more.
- Voice tidying keeps swearing as you said it instead of softening or
  masking it, and a tidy that masks words you said is refused, so your words
  appear as heard. When speech recognition itself wrote a swear word as
  "f***", tidying writes it out only when the first letter, length and
  sentence leave one possible word, and otherwise leaves the mask. Masked
  words also no longer lose asterisks when the tidied text is cleaned up.
- An opened Rem task now shows in the Rem sidebar in place of the task list,
  with a back arrow at the top left that returns to every task, like leaving a
  thread. The chat keeps its full width instead of sharing it with the task.
  Opening a task from a card in the chat brings the Rem sidebar forward, and
  **View in conversation** keeps the task open while the chat scrolls to the
  message. Half-edited tasks survive switching to another plugin and back, and
  the form fits the sidebar at its narrowest.
- Rem's chat no longer scrolls sideways in the side pane. Saved-report cards
  shorten long titles and keep their **Open** button in view, and a task's
  progress steps wrap onto two rows in narrow panes.
- Moving Rem's chat between the main area and the side pane no longer freezes
  the window. The chat now moves as it is instead of being rebuilt, so it keeps
  your place, an open task form and the memory panel, and messages scrolled out
  of view skip layout until they come near. With a 700-message history a move
  went from over a second to about 60 ms. While Rem works, a status update
  redraws only the task cards that changed.
- Dictating into a microphone that sends no sound, such as a headset with its
  mic muted or switched off, no longer just shows a flat line. After two
  seconds Raticode names the microphone, says it may be muted or off, and keeps
  listening, so your words come through as soon as it's unmuted. The microphone
  test in Settings > Devices says the same.
- Phones connected through Tailscale no longer drop when the desktop's Tailscale
  briefly restarts, wakes from sleep or answers slowly, and no longer forget the
  desktop's Tailscale address right after the desktop starts. A phone that
  reconnects replaces its own dead sessions, so they can't use up the desktop's
  connection slots.
- Sharing your phone screen with a voice request no longer blocks work you ask
  for in your own words. Rem decides that work again without the screen, so
  anything only the screen asks for still doesn't happen.
- A message you send while Rem is still replying, from the desktop or the
  phone, including a reply typed into a Rem alert or said in voice mode, no
  longer comes back with "Rem is still replying; try again shortly" on the
  phone, and on the desktop it is no longer lost if the window reloads while it
  waits. Rem keeps it, shows it as **Sends when Rem finishes replying** on both,
  and answers it next, in the order it arrived. Up to five can wait.
- Rem's reply as it is being written on the phone no longer comes out garbled
  when Rem has to ask its model again partway through, for example to fix its
  own task changes, even if the phone lost its connection in between. The
  phone now starts over with the new text.
- If clearing Rem's history gives up because a worker won't stop, the message
  Rem was answering is answered again instead of being left without a reply.
- A delegated conversation no longer stops when Rem's own verdict on it comes
  back malformed once; Rem asks again. A worker that answers a conversation
  with nothing is retried, as empty worker turns already were.
- When Rem can't finish a request, the decision that failed is kept with its
  error reply in Rem's own records, so the cause can be traced later. It isn't
  sent to the apps, and nothing is kept when the request carried text from the
  phone's screen.
- Asking Rem to build what an earlier research task proposed no longer fails
  with "Changing projects requires updating the task first". When Rem moves a
  task's work into a project, the work continues in a new thread in that
  project.
- Rem fixes its own mistakes in a reply's task changes, such as a change to a
  task that doesn't exist, two changes to one task or a field the action can't
  change, by asking its model once more. Before, the whole reply failed.
- A dropped connection no longer stops Rem's work for good. Claude Code's
  "API Error: Connection error.", Codex's "error sending request" and similar
  network errors now retry after a short wait, as overloads already did. So
  does a worker turn that ends cleanly with no answer, which used to send the
  provider's raw output to review or block the task with "Worker ended without
  a result".
- Rem's own chat replies on Codex no longer fail when Codex reconnected and
  then finished, and Codex's error text is shown instead of "Provider reported
  a failed response". This also applies to workflow agent nodes.
- A desktop or worker thread whose provider exits without an answer shows
  "The provider ended its turn without a final answer." instead of the
  provider's raw output.
- Closing Raticode while Rem is replying no longer answers your message with
  "Rem stopped". Rem answers it after it starts again.
- A reply that asks to read earlier messages and also proposes tasks now does
  the read and decides again, never acting on that first reply. Before, the
  reply failed.
- Rem reads a reviewer's verdict even when the review quotes a small JSON
  example before it, and never mistakes a provider's own records for its
  answer.
- A task update that keeps failing to post waits longer between tries instead
  of retrying, and possibly calling the chat model, several times a second.
- A Rem research report that couldn't be saved no longer fails with "Swarm tool
  failed. Retry or ask the orchestrator to inspect it.", even with Swarms turned
  off. Rem's report tool shares a tool server with Swarms, and that server hid
  the real reason. Now the worker is told when a report name is already taken
  and which free name to use, when a path is outside the report folder, or when
  a report was written but its receipt couldn't be recorded. Saved reports are
  still never replaced, and a full path inside the report folder now works.
  Rem's follow-up quotes the save error, and Rem stops after one follow-up when
  the save fails the same way again instead of asking for more identical
  saves. Tasks other than research are no longer told to save with a report
  tool they don't have.
- A picture or video in a chat whose file was moved or deleted still says it's
  no longer on this computer, without the desktop logging an error and stack
  trace each time the chat shows it.
- When the phone drops its connection partway through a reply, the desktop ends
  that session quietly instead of logging "socket.send() raised exception." for
  each remaining piece of the reply. The phone resumes where it left off when it
  reconnects, as before.
- A Claude Code turn that hit a dropped connection, retried and then finished
  normally no longer counts as failed. Before, the retry left behind an
  "unknown" error that blocked a finished Rem task after its review had passed.
- **Clean up branches** in Source control now also removes a branch, and its
  worktree, when a branch you always keep (or the default branch) is on the
  same commit, such as a finished branch that `dev` was fast-forwarded to. It
  still keeps branches with their own commits, worktrees with uncommitted or
  untracked files, and locked ones. It now also keeps worktrees a program is
  working in, worktrees whose branch has no commits yet, and Rem's, swarms' and
  organizations' task worktrees. Each branch is checked again right before it
  is deleted, so one that changes during cleanup is kept.

## 0.5.0 - 2026-11-03

Changes since the `v0.4.0` tag.

### Added

- Raticode Mobile can let Rem read the screen you're looking at for one voice
  request, when you turn that on. The text is used for that reply only and isn't
  saved; Rem's answer is kept like any reply. Whatever the AI returns, a reply
  that saw a screen only answers: it never starts or changes tasks, saves
  memories, sends files or makes phone cards.
- Pictures and videos Rem sends show right in its chat, on the desktop and the
  phone. Click or tap a picture to see it large, or a video to play it. Web
  images in chat open large too, with a button for the browser.
- Rem's memory works more like ChatGPT's and Claude's, with any provider. Ask
  Rem to change or forget something it remembers and it edits that memory
  instead of saving a second one. A reply that saves, changes or forgets a
  memory says so, with Undo. What Rem remembers can pause new saves or turn
  memory off, add your own memories and copy them all, on the desktop and the
  phone. Rem won't save anything that looks like a password, key or token. Task
  workers on every provider now get your saved preferences, prompts send the
  most relevant memories once there are many, and Claude Code and Codex no
  longer keep copies of Rem's chat sessions on disk.
- Rem can send you any file this computer's account can read, not only files in
  an open project or the Second Brain, when you ask for it and its path is in
  your conversation. Password and key folders, the coding agents' sign-ins
  (such as `~/.claude` and `~/.codex`), files named like tokens, credentials or
  keys, and Raticode's own data are sent only when your message names the
  exact path.
  Paired phones receive these files too.
- Rem can send files a task listed by folder and name, such as "Screenshots are
  in `/dir/`:" followed by the file names, instead of saying their paths aren't in
  your conversation. When none of the files can be sent, Rem no longer says
  "Here they are" above the reasons.
- When you ask Rem to send something it first has to find or make, such as "Send
  me a video", the file now arrives with the task's update when it finishes,
  instead of waiting for you to ask again. A phone that asked gets it too. It
  goes through the same checks as any file Rem sends, and repeating schedules
  never send files on their own.
- Rem's chat shows richer results on the desktop and the phone. Finished tasks
  get a card with their checks, saved reports and the web pages the work used.
  Running tasks show Plan, Work, Check and Report with their checks and time.
  Replies can open a Details section with tables, highlighted code and simple
  charts, and offer up to three suggested replies. While Rem replies it says
  what it is doing, and Claude Code replies appear as they are written. Each
  reply has Copy, Ask about this and its model and time. Web images in chat now
  load through Raticode, so sites don't see your computer's own request.
- Optional Tailscale access for paired phones away from home. Off by default
  under Paired devices. Raticode also listens on this computer's Tailscale
  address and keeps the Wi-Fi connection, pairing and encryption unchanged.
  Settings explains how to sign in with your own account and limit access to
  Raticode's port. Raticode never signs in to Tailscale or changes its settings.
- Run a Rem thread on another paired computer. Choose it in Run on, next to the
  permissions menu, when you start a thread. The other computer opts in under
  Paired devices, uses its own projects and sign-ins, and streams its progress
  back. Turns sent from your phone in that thread run there too.
- Rem is no longer experimental. Its home is in the activity rail for
  everyone, with no Feature Preview switch. If you hid Rem from the sidebar,
  it stays hidden until you show it again in Settings > Plugins.
- Feature Preview in Developer settings has a switch for every experimental
  feature: Swarms, Organizations, Second Brain, and phone and desktop pairing.
  Features that are off are hidden everywhere else. Organizations and pairing
  no longer need an environment variable at launch.
- Rem's chat can use its own provider, model and effort in Settings > Rem, so
  a fast model answers in chat while tasks and threads keep a stronger one.
- Claude Code replies appear word by word in Rem threads instead of all at once.
- Rem threads that use the web show cards for the pages Rem cited, read and
  found, with titles and thumbnails, plus video cards for YouTube links. Rem is
  told to show real images from pages it read when they help.

### Changed

- Release checks and candidate builds now run on pushes to `stage` instead of
  `main`. When a candidate is ready, squash merge `stage` into `main` and tag the
  squash commit; publishing checks that it has exactly the candidate's files.
  A signing environment set up for `main` needs its branch rule changed to `stage`.

### Fixed

- Tapping a file link in a Rem reply's Details on the phone fetches the file,
  instead of saying the link isn't in the message. A file link in Rem's chat
  also opens files outside open projects, the same files Rem can attach; credential
  stores, secret-looking files and Raticode's own data still stay on the desktop.
- A paired phone no longer gets stuck unable to reconnect until Raticode Mobile
  is reinstalled. When the desktop turned down something the phone had queued,
  such as a download whose file expired while the phone slept, it hung up
  instead of answering, and the phone sent the same request again on every
  reconnect. The desktop now answers, and the phone drops that request and says
  why. A phone that is stuck this way recovers once the desktop is updated, with
  no reinstall or new pairing.
- A workflow run can't be resumed twice at once. The desktop, a paired phone
  and `gof` used to be able to start the same resume together and redo finished
  work. A crash never leaves a run unable to resume.
- Rem's chat saves each reply once. A finished reply used to be written to
  conversation storage a second time.
- Crash reports, Linux packages and Arch packages link to the
  `zacharyivie/Raticode` repository instead of its previous address.
- Phone threads no longer show compaction memory or continuation notes as
  messages, and those hidden rows no longer split a run of thoughts into two
  groups.
- A task's work thread is readable on the phone. The phone used to get the
  newest 120 transcript records one by one, almost all of them tool and
  thinking steps, so the instruction and the report fell out of view. The
  desktop now folds each run of steps into one group, as its own thread pane
  does, and sends replies whole instead of cut at 4,000 characters.
- Source control updates on its own when worktrees are created or removed, by
  Raticode, agents, swarms or `git worktree` in a terminal, and when commits or
  staged changes land. History refreshes while it is open, and the refresh
  button still works.
- Source control History keeps commit text on the left and the branch graph on
  the right, so a wide graph no longer cuts the text off. The text gets about
  two thirds of the panel, and a scrollbar under the graph shows the rest.
- Pairing another computer has its own choice in Pair a device, with clear steps
  to create an invitation link on one computer and paste it on the other.
- Paired desktops work in both directions without typing an address, keep each
  other's status current, and stay fast over time. Every paired machine,
  including ones paired with another desktop, is listed on each desktop and
  phone, and work can target threads the other desktop shared instead of
  copied IDs.

### Security

- Rem no longer sends password and key folders, the coding agents' sign-ins,
  files named like tokens, credentials or keys, or Raticode's own data just
  because they sit in an open project or the Second Brain. Your message has
  to name the exact path, and asking for `id_ed25519.pub` no longer releases
  `id_ed25519`. Tapping a link to such a file on the phone is refused too.
- Packaged desktop builds encrypt the built-in browser's cookies with the
  computer's key store. Existing cookies keep working and are encrypted as
  sites update them.
- Raticode's data folder is private to your account, so other accounts on the
  computer can't read conversations, job logs or databases.
- Claude Code turns read their tool connections from a private file instead of
  the command line, which other accounts on the computer can see.

## 0.4.0 - 2026-10-28

Changes since the `v0.3.9` tag.

### Added

- Rem's home, opened from the rat-face tab: one continuous conversation plus the
  work Rem is responsible for. Rem answers simple questions directly and starts a
  linked worker thread for anything else. Tasks can run once or on a schedule,
  are grouped as Working on, Needs you, Coming up, Paused and Done, and show
  their progress, checks and review threads.
- A Second Brain library of local folders with exact and semantic search,
  collections, saved searches, pinned passages, cited research and reports.
  Brains are independent of projects; closing one never deletes its folder.
- Use Raticode from a paired phone. Per-phone opt-ins, both off by default,
  allow answering workflow and swarm approvals and controlling swarms, or
  talking to Rem, managing its tasks, running organizations, checking usage and
  changing display settings. Work still runs on the desktop under its approval
  policies; files, terminals, the browser and credentials stay there.
- Preview a workflow run before starting it, including its inputs, file access
  and how many items each loop will process.
- Rattish validation warns about resource limits, such as bounded watch queues
  and file-scan limits.
- A public website with installation, workflow, node and feature documentation.
- Rem's Browser tool drives Raticode's own browser tabs in the background, so you
  keep working while several threads test pages in parallel. Settings > Browser can
  switch Rem back to an external Playwright browser, visible or headless.
- The integrated browser behaves like a full browser: links that open new tabs,
  sign-in pop-ups, per-site permission prompts, a downloads list, a security
  indicator with site information, friendly error and certificate pages, history
  with address-bar suggestions, bookmarks, reopen closed tab, per-site zoom,
  printing, Save as PDF, HTTP sign-in, spell checking and audio muting. Restored
  tabs keep their back/forward history, and long-hidden tabs free their memory.
- Share a browser tab with Rem, pause Rem, or take over a tab Rem opened. Rem's
  tabs show what it did, outline the elements it uses, and ask before it submits
  forms, uploads files or runs scripts on signed-in pages. Rem can answer page
  dialogs, read same-origin frames and upload files from its project.
- A redesigned Rem Tools menu with switches, search and add forms, backed by a
  shared library of skills and MCP servers. Agents add entries with `gof rem`;
  the menu also finds Raticode, Agents, Claude and Codex skill folders.
  Skills now include their descriptions and are readable by every provider.
- A Plugins settings section for the left sidebar. Show or hide each plugin,
  drag plugins into order in the sidebar or settings, and lock their positions.
  File explorer is always shown. Rem, Swarms, Organizations and Second Brain
  are experimental: they stay listed but are off until turned on.

### Changed

- Paired phones and desktops connect only over the local network. The internet
  relay has been removed.

### Fixed

- Fill in provider allowances without extra setup. Cursor, Antigravity, Grok
  and OpenCode's Claude or ChatGPT sign-ins report usage from the signed-in
  CLI. Allowances refresh in the background and after provider activity.
  Copilot Free's elapsed reset dates no longer mark fresh readings out of date,
  and Cursor runs record tokens.
- Keep Claude usage current without handling Claude credentials. Claude Code
  reports its five-hour, weekly and model-specific limits through its own
  `/usage` command, with hooks and MCP servers disabled for the check. Each
  Claude turn in Raticode updates the limits at no extra cost, and checks back
  off after failures so Claude's rate-limited usage service is not overloaded.
- Show each workflow's real state in the Workflows sidebar: running, failed,
  stopped or invalid with its first compile error, instead of always "Ready".
  Show the name the workflow file declares, and when it last ran.
- Rename and duplicate Rattish workflows from the sidebar. Duplicates leave
  files excluded by `.raticodeignore` behind.
- List runs newest first with their age and duration, and drop runs the
  backend has deleted. Fit small graphs at normal size when they open.
- Update locked anyio, pydantic, python-dotenv, tzdata, mypy, globals, wait-on,
  autoprefixer and eslint-plugin-react-hooks, and the release workflow's GitHub
  Actions. ESLint stays on 9.x until eslint-plugin-react supports ESLint 10.
- Update release browser tests for the grouped thread list, real workflow
  status, the new phone controls and Electron 45, and let release packaging
  rebuild native modules for Electron 45.

### Security

- Rem's browser access is now granted per turn and bound to its thread, and it
  ends when the turn ends or the Browser switch is off. The long-lived
  `browser-control.json` credential is no longer written and is deleted.
- Rem browses in its own profile. It uses your sign-ins only on sites you list
  in Settings > Browser. Local HTML previews run in a temporary profile.
- Pages can no longer open studio tabs, zoom or navigate by dispatching fake
  input; pop-ups need a real click. Downloads go through a managed list, files
  that can run code wait for review, and Rem's downloads are blocked by default.
- Upgrade Electron from 41.10.7 to 45.1.0 (Chromium 146 to 156). Electron 41
  stopped receiving Chromium security fixes in August 2026, so web pages ran on
  an engine ten releases behind Chrome.
- Integrated browser tabs present a consistent identity. They send the
  `Sec-CH-UA` client hint headers Electron omits, matching what page scripts
  report. Opted-in sites get detailed hints through `Accept-CH` and
  `Critical-CH`. The user agent uses Chrome's reduced format and
  `Accept-Language` matches the page's languages. Google sign-in no longer
  reports "This browser or app may not be secure", and sign-in pop-ups no
  longer announce Electron and Raticode.
- Upgrade locked Pillow to 13.0.0 through fastembed 0.9.1, pypdf to 6.21.3,
  filelock to 4.2.4, msgpack to 1.2.4, certifi to 2026.10.23 and setuptools to
  84.2.1 to address their published advisories.
- Upgrade the frontend's locked undici, Vite 7.3.7, source-map-js,
  follow-redirects, shell-quote, fast-uri and joi to patched releases.
- Review and record licenses for the Second Brain dependencies. Ship upstream
  license texts for loguru, flatbuffers and tokenizers, whose wheels omit them,
  and include onnxruntime's third-party notices.
- Build and test with Node.js 22.23.4, which fixes the October 21, 2026 Node.js
  security release (including a Brotli decoder out-of-bounds write and TLS
  hostname verification bypasses). The desktop app's Electron 45.1.0 already
  bundles the patched Node.js 24.22.1.

## 0.3.9 - 2026-10-03

Changes since the `v0.3.8` tag.

### Added

- Resume provider conversations across turns and restarts, with incremental
  prompts, duplicate-send protection and context-aware provider handoffs.
  Cursor can retry its observed malformed-response error in the same session.
- Git history graphs with branch, remote and tag filters, ancestry search,
  tracking badges and adjustable history limits.
- Animated image, video and audio previews with seeking and playback controls.
  Pause playback when its editor tab becomes inactive.
- Explorer range selection with Shift-click, group dragging, copy/cut across
  projects, native file drops and duplicate-file decisions. Keep both, replace
  or cancel; apply the choice to duplicates within the same paste or drop.
- Recover unsaved editor drafts after restart. Add browser-page Find, shared
  editing commands, language workers and terminal shell selection.
- Shortcut validation, reduced-motion preferences, automatic thought collapsing,
  and report theme import/export.

### Fixed

- Replace pasted and dragged files with their incoming contents, refresh open
  editors, and confirm deletion of multiple selected files with their count.
- Preserve both source and destination when replacement fails. Refuse folder
  replacement when destination files change during copying, including nested
  edits that leave the destination folder's own timestamp unchanged.
- Preserve resource and permission settings across provider changes, validate
  MCP configuration, renew project access and handle missing worktrees safely.
- Improve provider image handling, reasoning/answer separation, bounded protocol
  records and provider error reporting.
- Run file/media browser regressions in release validation, install their FFmpeg
  prerequisite and isolate the fixture's clipboard and saved state. Wait for
  lazy syntax coloring and media playback to become ready on busy release runners.

### Security

- Upgrade locked urllib3 to 2.8.0 to address three streaming and HTTPS proxy
  advisories. Review and retain its MIT license notice.
- Remove the vulnerable braces dependency chain by migrating the CSS build to
  Tailwind 4. Preserve the studio palette, selector precedence and existing
  radius, shadow, ring, placeholder and outline defaults.

### Release limitations

- Native Windows/macOS installer and update acceptance remains part of candidate
  review. Arch checksums must match the actual published candidate artifacts.
  Organizations and network device pairing retain their experimental gates.
  See `docs/releasing.md` and `docs/security/device-release.md`.

## 0.3.8 - 2026-09-30

Changes since the `v0.3.7` tag.

### Added

- Provider usage dashboard with recorded tokens, costs, subscription windows and
  explicit unknown coverage. Optional reporting credentials for Claude, Cursor,
  OpenAI and Anthropic stay in the OS credential store, separate from inference.
- Read-only, side-by-side commit diffs with text search, next/previous match
  navigation, highlighting, and include/exclude file filters.
- Independent report themes with AI-generated previews, reference images,
  configurable generation settings and streamed progress. Reports can use
  Markdown, standalone HTML, slides or desktop-rendered PDF.
- Background commit-message and report-theme generation that survives navigation.
  Optional auto-commit uses the captured staged snapshot, preserves later edits,
  runs Git hooks and refuses to overwrite a branch that moved during generation.
- Rename Rem threads and configure a shared commit-message template for drafts
  and chat commits. Fork user messages or final replies; replay a forked user
  message in its new thread.
- Experimental organizations with persistent Rem employees, reporting charts,
  teams, project ownership, initiatives, tasks, approvals, independent review,
  routines, usage limits, configuration history and operational backups.
  Optional managed execution supports swarms, paired desktops, HTTPS gateways
  and explicitly authorized Rattish workflows.

### Changed

- Organizations is disabled by default. Quit and relaunch Raticode with
  `RATICODE_EXPERIMENTAL_ORGANIZATIONS=1` to opt in. The backend blocks management,
  new execution and routine webhooks while disabled, and omits organization tools
  from Rem. Existing data is preserved; recovery still attempts to stop earlier
  authorized jobs. The sidebar explains experimental access.
- Combine microphone and pairing controls under Settings > Devices. Improve
  select controls and move commit-message preferences into their own editor.
- Use plain bullets in default commit messages. Preserve authored report themes
  and full-page backgrounds in PDF output.

### Fixed

- Update locked `brace-expansion` and `fast-uri` dependencies to fix denial-of-service
  and URI host-normalization advisories. Print failed npm audit reports in release
  validation logs while retaining the audit failure and downloadable evidence.
- Prevent competing runners from claiming and executing the same queued workflow.
  Keep active runner ownership and heartbeat updates through long jobs and
  cancellation, and preserve terminal status when completion races with Stop.
- Pass CLI runner inputs to the executor, validate them before enqueueing, and
  retain absolute workflow paths when the worker uses another working directory.
- Keep revision inputs in new code review templates from executing shell commands
  or injecting Git options, and disable external diff and text conversion commands.
- Preserve all organization template tasks and their recurring intervals when
  task IDs normalize to the same export filename.
- Keep credentials out of malformed HTTP header, method and URL path errors
  recorded in workflow failures and notification diagnostics.
- Keep MCP tools available after requests with deeply nested JSON or escaped
  lone Unicode surrogates, rejecting excessive nesting before invoking tools.
- Keep credentials out of HTTP network-policy failure details and malformed URL
  errors, and handle malformed HTTP authorities without crashing compilation.
- Save provider profiles atomically with private file permissions, preserving
  existing profiles on write failure and preventing writes through file links.
- Keep Stop, timeout and task-cancellation cleanup active when a subprocess parent
  exits while its children still hold output pipes open.
- Reject workflow bundles with case-colliding paths or file/directory conflicts
  before extraction, and prevent exports that would produce those bundles.
- Export files with timestamps outside ZIP's supported range by clamping archive
  timestamps to 1980–2107 without changing the original files.
- Keep Stop and timeout active while sending large prompts to provider processes,
  drain output concurrently, and retain provider errors when input closes early.
- Preserve Unicode characters split across subprocess output reads.
- Stop remaining POSIX child processes even when their parent exits before them.
- Allow concurrent atomic saves to create the same new output folder without
  failing one save, while still rejecting replaced files and symbolic links.
- Honor stop requests in direct OpenAI and Anthropic API calls. Skip requests
  already stopped, close active HTTP connections on stop and return a stopped
  result instead of accepting a response that arrived during cancellation.
- Accept files and folders whose names begin with two dots inside approved paths.
  Reject copying a folder into such a descendant before creating recursive copies.
- Restore selected MCP tools, including Second Brain, in Cursor by nesting the
  temporary plugin folder and matching its directory name to its permission grants.
- Stop acknowledging device file-status acknowledgments, and remove queued chunks
  when a transfer finishes or is cancelled so reconnects do not resend them.
- Reject incomplete device-relay responses and handle broken chunk framing
  through the relay's existing retry and session-recovery path.
- Reject incomplete local MCP request bodies before invoking a tool, even when
  the received fragment is valid JSON.
- Reject incomplete HTTP bodies in usage reporting, remote organization job
  receipts, package downloads and PDF rendering. Truncated PDF responses return
  a recoverable report-tool error without publishing partial files.
- Reject files replaced by named pipes during desktop copying without hanging
  while waiting for a pipe writer.
- Recover conversation archives after an interrupted journal write, retaining
  complete history and removing only the unfinished final record before retrying.
- Keep Second Brain and report tools available after malformed MCP tool calls,
  returning an invalid-parameters response instead of terminating the server.
- Reject truncated HTTP responses instead of treating partial content as a
  successful request. Accept bodyless HEAD and 304 responses whose Content-Length
  describes a representation larger than the response limit.
- Reject Windows drive paths, alternate data streams, device names and ambiguous
  path spellings in workflow bundles before extraction. Export rejects filenames
  that cannot safely round-trip across supported platforms.
- Preserve executable script permissions when importing workflow bundles on
  POSIX systems, without restoring setuid, setgid or sticky bits.
- Refuse workflow export inputs replaced by symbolic links after the folder scan,
  preventing unrelated local files from entering a shared bundle.
- Publish the selected Git branch even when a tag has the same name, and set its
  upstream without pushing the tag.
- Preserve local branch names when a tag has the same name, keeping branch
  selection and merge/rebase previews available.
- Reject organization evidence files replaced by symlinks and bound reads to
  10 MB. Workflow previews compile the same bytes used for their source hash.
- Preserve worktree folder names containing newlines in the worktree list and
  merge/rebase destination lookup.
- Handle concurrent legacy workflow migration when another caller removes the
  old filename during the identity check, preserving the migrated source.
- Ignore malformed background-generation records during startup so a damaged job
  cannot prevent the backend from opening or hide valid saved results.
- Preserve commit diff editors and focus while search and file filters change.
- Stop managed swarms when a launch reply is lost or authorization is revoked
  immediately after launch. Do not submit a remote job already cancelled during
  setup.
- Reconcile interrupted remote organization jobs in the background so unreachable
  gateways cannot block backend startup.
- Include the new Rem actions, commit diff, usage, report theme/output and
  organization browser regressions in release source validation.
- Add the reviewed MIT license entry for locked PyYAML 6.0.3, allowing the
  third-party notice collector to complete.

### Security

- Reject swarm artifact files replaced by symbolic links or named pipes after
  validation, keeping verification inside the workspace and avoiding blocked reads.
- Redact complete URL credentials in desktop logs, including passwords containing
  `@`, uppercase HTTP schemes, and username-only URLs.
- Guard working-tree diff previews and conflict-marker reads against replaced
  symbolic links and named pipes, and enforce their 16 MB limit while reading.
- Redact complete Basic and Bearer credentials and quoted secrets in desktop
  logs, including token punctuation, spaces and escaped quotes.
- Recheck organization workflow source reads at launch without following links,
  enforce the 10 MB limit and verify the preview's source hash before compilation.
- Scope device file acknowledgments and cancellation to the transfer's authorized
  thread before removing pending chunks or stopping a send.
- Apply a fixed five-second request-read deadline to local Rem and swarm tool
  connections. Slow header or body trickles can no longer hold their connection
  slots indefinitely; dispatched tool calls retain their existing execution time.
- Recheck turn-scoped tool authorization after reading a request body. Requests
  delayed until after token revocation or server shutdown can no longer invoke
  Rem, fleet, swarm or organization tools with the expired grant.
- Bound search-and-replace verification reads to 2 MB, including files that grow
  after search or after the replacement size check, before changing any content.
- Reject attachment directory swaps during conversation archiving and bound
  actual attachment reads to 20 MB, including files that grow after their size check.
- Require an explicit HTTP network allowlist entry for non-public shared addresses
  in 100.64.0.0/10, including DNS results and IPv4-mapped IPv6 addresses, preventing
  unapproved requests to services reachable through carrier or VPN routes.
- Reject file and directory links swapped during project search, text editing and
  image previews. Bound actual reads to 2 MB for search/text and 25 MB for images,
  including files that grow after their size check.
- Store uploaded and forked chat attachments atomically without following storage
  directory links. Refuse swapped source links, bound fork reads to 20 MB per file,
  and prevent failure cleanup from following a replaced destination directory.
- Disable Git text converters in editor line, merge, rebase and stash previews.
  Read-only previews now show raw changes without invoking configured converters
  that could execute commands or hide changed lines.
- Validate saved generation-job IDs against their filenames before recovery.
  Read job records without following symlinks and publish private files atomically,
  preventing cached IDs or predictable temporary links from redirecting writes.
- Keep staged-diff reads inside the selected project folder. Background commit
  generation requires opening the repository root before capturing all staged
  changes, preventing a subfolder request from silently expanding its scope.
- Refuse symlink swaps during organization package reads and enforce the byte
  limit on actual content, including files that grow after their size check.
  Write cached organization skills atomically without following destination links.
- Compare the checked swarm configuration again under the launch lock. A concurrent
  change to permissions, resources or other settings now rejects the launch.
- Restrict external browser links to HTTP and HTTPS. Render PDFs in an isolated
  Chromium session with scripts, navigation, permissions and external requests
  disabled; require a private token for the local rendering service.
- Align Claude Code plan-mode tools and commit-diff handling with read-only
  permission constraints.

### Release limitations

- Organizations remains experimental. Live gateway interoperability, provider
  behavior and paired-desktop execution need release-package validation. Budget
  enforcement depends on reported usage and cannot sandbox native provider children.
- Native installer/update checks on Windows and macOS remain part of candidate
  review. Refresh Arch package checksums from the actual 0.3.8 artifacts before
  distributing those package recipes. See `docs/releasing.md`.

## 0.3.7 - 2026-09-24

Changes since the `v0.3.6` tag.

### Added

- Start a Rem thread in the background with Ctrl+Enter from the thread list.
  Stay on the list, clear the composer, and animate the new running thread into
  view. Enter opens the new thread; Shift+Enter inserts a new line.
- Fork Rem threads from messages and thought history. Copy history through the
  selected point, provider and model settings, permissions, resources, project
  scope, and attachments. Fork attachments remain available if the original
  thread is deleted; file-change undo stays with the original thread.
- Add Allowed and Denied model columns for each provider, with arrows to move
  selected models and double arrows to allow or deny all. Save these preferences
  across restarts and hide denied models from model dropdowns.
- Choose a dedicated commit-message provider and model in Settings > Providers,
  independently of the active Rem conversation. Keep the option to use the active
  Rem selection and reject disabled providers or denied models when drafting.
- Support commit-message drafting with Cursor, GitHub Copilot, OpenCode,
  xAI/Grok, and Antigravity alongside Codex and Claude Code.

### Changed

- Replace the commit-message Rem button with a rat-and-sparkles action icon.
- Move threads up the list when the user sends a message or a turn finishes.
  Streamed thoughts and intermediate agent messages no longer reorder the list,
  including updates received from paired devices.
- Show tools, skills, and MCP controls on the thread list so resources can be
  selected before starting a thread. Enable web search in new defaults while
  preserving explicitly saved off settings.
- Put the thread-start keyboard hints in one horizontal row beneath the composer.
- Give every settings category a distinct icon, including Providers, Rem, Memory,
  Paired devices, and Developer.

### Fixed

- Restore the macOS login-shell PATH before provider discovery so Dock and Finder
  launches can find provider CLIs installed through the shell.
- Keep the global Run workflow shortcut from intercepting Ctrl+Enter in the Rem
  composer. Capture thread resources before the first request, including when
  starting in the background.
- Center thread activity spinners and unread completion dots with the archive
  and menu buttons.
- Preserve global scope when reopening a global thread.
- Accept Markdown-wrapped Conventional Commit messages, use Cursor's final
  answer instead of intermediate commentary, and retry invalid formatting once.
  Report provider failures without treating them as formatting errors.
- Capture staged changes once for commit-message generation and reuse the same
  diff for formatting retries. Reject empty or oversized index snapshots before
  launching a provider.

### Security

- Read the Git index with external diff helpers and text conversion disabled.
  Run Codex and Claude commit drafting from a temporary directory containing the
  captured diff instead of the project. Claude can only use its Read tool for
  large diffs; remove its Git shell-command grants. Codex retains its read-only
  sandbox.
- Restrict Cursor, Copilot, and OpenCode commit drafting to read tools, with
  shell and write access disabled. Keep Grok and Antigravity on their native
  CLI-managed permission policies.

### Release limitations

- Dependency advisory scans and the full test suite still need verification in
  an environment with network and local socket access.
- macOS Dock provider discovery and live commit drafting require checks with the
  release package. Refresh the Arch package checksums after building the 0.3.7
  artifacts. See `docs/releasing.md`.

## 0.3.6 - 2026-09-22

Changes since the `v0.3.5` tag.

### Changed

- Show every provider section immediately in Settings. Retain saved preferences
  and cached model catalogs while providers refresh independently in the
  background each time Settings opens.
- List each project's root worktree once in the project selector. Opening a
  linked worktree selects it under its root project, and previously saved
  worktree entries consolidate without losing the active selection.
- Keep branch and worktree switching in Source Control > Branches. Branch rows
  are clickable and mark the current branch with a purple bar. Remove the branch
  dropdowns from Source Control and the global toolbar.
- Move Runs from the toolbar to a bottom-panel tab beside Run Timeline, retaining
  run counts, filters, and controls.
- Offer the matching Mac DMG download and manual installation instructions for
  unsigned macOS updates.

### Fixed

- Open sibling worktrees and other accessible desktop folders without requiring
  prior picker approval. Keep desktop navigation independent of backend grants;
  project selection still registers access for backend project services.
- Handle macOS temporary-folder aliases when capturing Rem file changes and
  loading speech models. Unreadable snapshots no longer fail a completed turn
  and disable undo with an explanation.
- Include the macOS Vosk speech library, microphone usage declaration, and audio
  entitlements in desktop packages.
- Clear the downloading state when an automatic update download fails.
- Audit every locked Python package version when platforms require different
  versions of the same package. Reject incomplete or skipped audit results and
  discard stale evidence before each scan.

### Release limitations

- Paired-device networking remains experimental and opt-in, with the acceptance
  gates documented in `docs/security/device-release.md` still open.
- macOS manual updates and microphone permissions require testing with the exact
  release package. See `docs/releasing.md`.

## 0.3.5 - 2026-09-22

Changes since the `v0.3.4` tag.

### Added

- Experimental pairing with Android phones and other desktops, with locally
  confirmed identities, encrypted LAN and relay messaging, protected credential
  storage, and device revocation and removal.
- Shared desktop and phone conversations with searchable history, grouped tool
  activity, attachment labels, and running-turn status. Phones can create,
  configure, pin, archive, and request deletion of shared threads.
- Scoped file transfers and delegation to paired desktop workers, with local
  authorization, durable request tracking, and replay protection.

### Changed

- Confirming a new phone pairing enables desktop thread and project sync by
  default. Existing phones retain their sync setting. Shared phones act as the
  same user and can change provider permissions; legacy scoped grants retain
  their limits. Desktop must remain open to synchronize archived history.

### Fixed

- Accept Cursor CLI builds without a build-date allowlist. Selected project and
  Global working folders use Cursor's workspace trust flag while retaining
  provider tool permissions.
- Share relay rate-limit cooldowns across subscriptions and pause sessions for
  the server's requested backoff.
- Reject named pipes during device file snapshots without blocking the device
  service while waiting for a writer.
- Include device dependencies and the protocol schema in packaged backends.
- Run paired-device and mobile-conversation browser regressions in the standard
  release validation suite.

### Release limitations

- Device networking remains experimental and requires explicit opt-in.
  Independent security review, physical phone and two-host testing, relay
  endurance, and exact-package acceptance remain open before public device
  support is advertised. See `docs/security/device-release.md`.

## 0.3.4 - 2026-09-19

Changes since the `v0.3.3` tag.

### Added

- Added a swarm inbox for human approvals and restart recovery decisions, with
  retained decision history.
- Swarm agents can work across multiple repositories. Named review worktrees
  are prepared for all projects before tasks are dispatched.
- Added Rem access to swarm workspaces, swarm diagnostics, and run completion
  handling.
- Added global project selection for Rem and thread creation in background
  projects.

### Changed

- Rem's conflict-resolution instructions now include completing the pending
  merge or rebase after resolving conflicts.
- Desktop backend path grants are queued and cached to avoid repeated requests.

### Fixed

- Updated AnyIO to 4.14.2 to address TLS hostname validation and process-pool
  stderr deadlock vulnerabilities, CVE-2026-63374 and CVE-2026-64847.
- Workflow discovery handles filesystem errors and files changing during scans.
- Cancel stale project discovery requests and preserve current results when
  switching projects.

## 0.3.3 - 2026-09-18

### Fixed

- Removed the desktop backend's 15-second startup timeout so slow cold starts
  can finish without the backend being terminated.

## 0.3.2 - 2026-09-18

Changes since the `v0.3.1` tag.

### Changed

- Settings → Providers now saves per-provider model and effort defaults that
  override discovered defaults when switching providers. Reset them to follow
  the provider again.
- Closing the desktop window now hides Raticode and keeps background work running.
  Reopen it from the tray or by launching Raticode again. Use the tray's
  "Quit Raticode and stop background work" action to exit.
- Rem turns now run independently of their HTTP connection, with disk-backed
  events for reconnecting without repeating provider work or delivered messages.
- Idle swarms now ask the coordinator to recover unfinished work rather than
  immediately failing. Coordinators can resolve uncertain attempts after
  inspecting retained effects, and repair attempts have no fixed count limit.
- Removed the global default swarm concurrency ceiling and automatic stall-turn
  pauses. Per-swarm concurrency settings and manual pause/stop controls remain.
- Large chat histories are archived before compaction and summarized in chunks.
- Reduced startup work, file-tree and thread-list loading, Git branch queries,
  and rendering of collapsed tool output. The desktop opens maximized with a
  startup screen while the backend loads.

### Fixed

- Reconnect Rem when the initial response is lost after a turn has started.
  Reconnection uses the existing turn ID and never repeats the launch request.
- Preserve streamed thought batches through reconnection so conversation history
  commits a batch once instead of writing each event separately.
- Improved Rem edit attribution for Codex and Claude Code, and retained chat
  errors in conversation history. Stop requests made during startup are delivered
  once the turn is ready.
- Fixed Windows path comparisons across project, thread, terminal, and editor
  state, including drive-letter case, separators, and UNC paths.
- Preserved editor sessions across file moves and handled Git refreshes without
  discarding unsaved edits. Project selection becomes available before workflow
  discovery finishes.
- Fixed Grok MCP permission handling and preserved streamed ACP thought updates.

## 0.3.1 - 2026-09-17

Changes since the `v0.3.0` tag.

### Compatibility

- Removed Gemini CLI support. Select Antigravity (`agy`) and review its model,
  authentication, executable, and permission settings for existing Gemini CLI
  workflows, profiles, Rem threads, and swarm members. Gemini models remain
  available through Antigravity; provider settings are not migrated automatically.

- Workflow discovery now lists only managed workflows at
  `.raticode/<name>/workflow.rattish`. Move standalone and legacy workflows into
  this layout and explicitly migrate unregistered `.rad` sources. Existing files
  are not deleted, but workflows outside the managed layout no longer appear in
  the project list.
- Grok defaults to CLI-managed permissions. Strict Raticode tool restrictions
  remain unsupported for Grok and block sending when selected. Existing explicit
  thread permission choices are preserved.

### Added

- Added Cursor, GitHub Copilot, OpenCode, Grok, and Antigravity CLI
  provider adapters and their Rattish provider contracts.
- Added provider settings, browser sign-in, and model refresh after authentication.
  Cursor, Copilot, Grok, and Antigravity expose their native model and reasoning
  effort choices.
- Added steering for active Rem turns, including attachments, persistent delivery
  receipts, cancellation, and recovery after interruption. Conversation context
  survives provider changes.
- Added thread pinning, manual archiving, and confirmation before deletion.
- Added swarm Git permission settings for local operations and remote publishing,
  automatic task retries, lifecycle controls, and progress reporting.
- Added local file paths and `file://` navigation in the integrated browser, with
  local links routed through the editor's path authorization.

### Changed

- Removed fixed swarm run and output caps and the fixed terminal session ceiling.
- Reduced worktree discovery overhead and cleaned up unused worktrees. Backend
  access registration now happens when selecting a worktree rather than while
  enumerating every worktree.
- Isolated Electron development profiles from the installed application's profile.
- Updated thread headings and spacing, provider loading states, and permission
  feedback. Failed steering receipts no longer clutter the conversation.

### Fixed

- Default runners now detect Antigravity and Grok using the shared provider
  executable resolver, including configured paths and nvm installations.

- Ctrl+J creates a new browser tab on every press, including when a browser is
  already open or has page focus. Ctrl+T consistently creates a terminal in the
  selected project instead of sometimes creating a browser tab.
- Fixed terminal creation on first use and while the bottom panel is collapsed.
  Removed stale workflow context from project chat and kept terminal working
  directories tied to the selected project.
- Fixed Grok MCP startup injection and readiness checks, including the ACP
  `_x.ai/mcp/list` method and session-only transport placeholders.
- Fixed Cursor compatibility with verified September CLI builds and enabled MCP
  discovery. Provider health checks and planning now detect nvm-installed CLIs.
- Fixed Copilot invocation-directory trust and final-answer delivery. Model
  catalog policy denials are distinguished from authentication failures.
- Added an owned ACP subprocess transport with bounded lifetime, cancellation-safe
  teardown, deep-JSON rejection, and draining of buffered updates before final
  results or terminal errors.
- Fixed portable steering cancellation races and receipt recovery, and persisted
  per-thread permission selections across remounts.
- Protected verified swarm work when dismissing stale deliveries, prevented
  delivery recovery during active verification, and reused integration retries.
  Accepted worktrees are cleaned safely and progress history includes only valid
  objective snapshots.
- Confined swarm publishing to the intended repository and sanitized the packaged
  environment used for verification commands.
- Handled browser navigation failures and views closing during pending operations.
  Bounded backend startup stderr buffering and logged backend exits.
- Fixed release-candidate discovery so ready draft releases can be found
  independently of their tag names. Updated bundled dependency license notices.

## 0.2.6 - 2026-09-11

### Branding

- Rename the desktop product to Raticode across the UI, CLI messages,
  documentation, Rattish contracts, and release artifacts.
- Write new workflows and bundles with the `.raticode` names while retaining
  reads of previous workflows, bundles, and saved preferences. See the
  naming and compatibility guide.

### Added

- Added persistent desktop records for trusted project folders and a one-time
  migration of existing recent projects, including temporarily offline folders.
- Added release gates for Python lint, type checks, tests, and dependency audits,
  plus native terminal and Electron security smoke tests across platforms.
- Added verified release candidates on main, exact-file publication on version
  tags, artifact verification and provenance attestations. Releases default to
  unsigned; Windows signing and macOS signing/notarization are optional.
- Record signing status in candidate manifests and release notes. Unsigned macOS
  builds use manual update downloads.

### Changed

- Updated Electron to 41.10.7 and refreshed frontend, Python, and packaging
  dependencies to address dependency audit findings.
- Pinned GitHub Actions to commit hashes, added Dependabot updates, and made
  release validation and packaging use the same commit and locked dependencies.
- Reduced Rem change-tracking memory by storing file snapshots on disk and
  reusing unchanged contents. Bounded scans and throttled previews limit work
  on large projects while retaining compatibility with older undo records.
- Moved conversation archive writes to a worker, combined pending updates, and
  skipped unchanged archive writes. Cached message serialization and batched
  streamed updates reduce repeated work when saving long conversations.
- Added a filesystem-watched Second Brain search index with polling fallback,
  incremental updates, and immediate invalidation after saving a note.
- Reduced repeated Git commands, project validation, workflow discovery, and
  Rattish asset loading through caching and shared pending requests. Background
  polling pauses while the window is hidden and resumes on focus.

### Fixed

- Hardened backend authentication and origin checks across API methods and
  streaming responses, and kept backend credentials out of request URLs.
- Restricted folder grant renewal to previously authorized paths and required
  authorization for directory listings. Hardened file writes, workflow bundle
  extraction, chat undo, and Second Brain access against path traversal,
  symbolic links, and filesystem replacement races.
- Added a studio content security policy and navigation restrictions, denied
  protected permissions for remote pages, and kept microphone access scoped
  to the studio and local HTML previews isolated.
- Limited workflow HTTP responses to 16 MiB and enforced request deadlines and
  cancellation. Bounded backend connections, expensive requests, request-body
  sizes, and asynchronous job lifetimes.
- Verified speech-model archive and file hashes, rejected unsafe or oversized
  extraction layouts, and checked cached models for tampering.
- Fixed stale results during rapid project and worktree switching, repeated
  file-explorer refreshes, and late editor callbacks restoring closed-tab state.
- Fixed local Markdown link resolution and link target tooltips, and removed
  the dark backdrop from Rem's avatar sprites.
- Fixed release dry-run failures involving unsigned macOS certificate settings,
  Windows ZIP path normalization, and schema tests without an active project.
- Fixed Linux Electron platform smoke tests aborting on the unconfigured SUID
  sandbox helper by passing `--no-sandbox` when launching the test processes.

## 0.2.5 - 2026-09-10

### Fixed

- Fixed cached desktop folder grants skipping renewal after the backend's
  15-minute expiry, which could prevent new and existing Rem threads from
  sending messages when Second Brain was enabled.
- Fixed folder access renewal failures being silently ignored. Unavailable
  backends, timeouts, network errors, rejected registrations, and invalid
  acknowledgments now stop the pending action with a specific retry message.
  Failed renewal clears the stale cached grant so a later retry can recover.
- Replaced the generic bundle-path error for denied Second Brain access with
  guidance to retry the message, reselect the folder in Settings > Rem, or
  restart Raticode.
- Added folder registration success and failure logs with the folder path,
  HTTP status when available, elapsed time, and failure reason, plus a dedicated
  Second Brain access-denial log. Credentials and grant IDs stay out of these
  log entries.
- Added regression coverage for grant expiry and renewal, registration failures,
  stale-cache removal, credential-safe logging, and blocking chat until folder
  access renewal succeeds.

## 0.2.4 - 2026-09-10

### Added

- Added Rem resource settings for command execution, web search, skill folders,
  and HTTP or local stdio MCP servers, with defaults for new threads and
  per-thread selections that survive provider changes.
- Added a permissions selector beneath Rem's composer, with Codex sandbox modes
  and Claude Code permission modes, plus matching provider-profile options.
- Added conversation archiving to a chosen folder, including searchable thread
  metadata, message revision journals, tool activity, and attachments. Archived
  history remains available after a thread is deleted in Rem.
- Added Second Brain knowledge folders with local search, note reading, and
  report-saving tools for Rem. Reports support Markdown or standalone HTML,
  with selectable HTML design themes.
- Added project-wide search and replace with case, whole-word, and regex
  matching, include and exclude filters, file-level replacement, and navigation
  to matching lines.
- Added editor actions to ask Rem about selected text, request an explanation,
  and resolve Git conflicts with the relevant project and file context.
- Added source-control actions to stage, unstage, revert, and commit changes;
  switch branches; pull with fast-forward checks; push; and publish branches.
  The panel shows staged and unstaged diffs and upstream ahead/behind counts.
- Added stash-and-switch, stash previews and conflict checks, saved-stash
  application, and discard actions for individual stashes or all stashes.
- Added worktree merge and rebase previews, including squash, fast-forward-only,
  and explicit merge-commit strategies, plus source-worktree removal controls.
- Added inline conflict resolution with accept-current, accept-incoming, and
  accept-both actions, alongside merge and rebase continue and abort controls.
- Added commit-history actions for soft and hard resets, detached checkout,
  and creating branches or worktrees at a selected commit.
- Added Conventional Commits message generation from staged changes using
  Rem's selected provider, model, and effort.
- Added Developer settings with runtime diagnostics, data and log folder
  access, recent logs, developer tools, and backend restart. Desktop logs now
  collect backend and renderer errors with rotation and credential redaction.
- Added an animated Rem avatar with visibility and animation settings and
  reduced-motion support.

### Changed

- Established Rem as the coding agent across providers, preserving thread
  identity, conversation history, project context, and resource selections
  when the provider or model changes.
- Separated instructions, context, and requests in Rem and workflow Agent node
  prompts. Skills and tool schemas load on demand, and workflow context now
  includes full graph details only for the selected workflow.
- Paginated Rem's thread list and deferred message loading until a thread opens.
  Large pasted text becomes a file attachment instead of filling the composer.
- Refreshed the application logo and desktop icons, with indigo navigation,
  a warm stone editor, muted sage Rem panels, and a parchment terminal theme.
- Simplified project search controls, tightened Rem's welcome layout, and
  improved thread scrolling and worktree menu keyboard focus.

### Fixed

- Fixed conversation prompt construction silently dropping all but the last
  twelve messages, and made usage estimates reflect the prompt sent.
- Fixed desktop discovery and launch of Codex and Claude Code installed through
  nvm by making the provider's matching Node executable available on PATH.
- Fixed generated commit messages failing on large staged diffs by including
  every changed file with bounded, labeled patch excerpts.
- Fixed merge conflicts opening in the wrong worktree and made unresolved
  index entries and working-file resolutions visible until staged. Branch
  switching now excludes branches checked out in other worktrees and shows
  the branch name in repositories without an initial commit.
- Fixed integrated-browser focus and navigation before the guest is ready,
  stale attachment errors, and browser shortcuts intercepting terminal input.
- Fixed Rattish syntax highlighting for indented declarations and fields.
- Fixed workflow studio browser-test timeouts caused by counting unrelated
  settings tabs, updated stale editor and menu checks and desktop mocks, and
  improved headless execution and failure diagnostics.
- Fixed release lint errors and included macOS ZIP artifacts alongside DMGs
  so desktop updates have the required archive.
- Fixed same-version release-script runs skipping Arch checksum updates.

## 0.2.3 - 2026-09-05

### Added

- Added desktop menus for file, editor, selection, view, terminal, and help
  actions, including configured shortcuts and recent-project access.
- Added terminal Git editor handoff so commit, merge, and rebase messages open
  in the Code workspace and save before the editor request completes.
- Added page titles and favicons to integrated-browser tabs.

### Changed

- Reworked the integrated browser around isolated webview guests so pages stay
  live while tabs move between editor panes, and browser shortcuts and zoom
  follow the application settings.
- Improved split-pane tab dragging and kept overflowing tabs readable with a
  compact scrollbar that appears on interaction.
- Refreshed the Raticode browser home page.

### Fixed

- Refreshed open-editor Git baselines after external branch changes and
  rediscovered workflows whenever a recent project is reopened.
- Restored Claude Code streaming compatibility by enabling verbose output for
  its stream-json mode.

## 0.2.2 - 2026-09-03

### Added

- Added portable `.raticode` bundles for Rattish workflows, with preview,
  import, and export actions in the graph and empty-workspace screens.
- Added bundle validation for ignored files, unsafe archive paths, symbolic
  links, duplicate entries, compression ratios, file counts, and size limits.
- Added app-wide text zoom from 80% to 150%, recent-file cards in the empty IDE,
  tab cycling shortcuts, and save-or-discard prompts for unsaved files when
  autosave is disabled.
- Added a Raticode browser home page, configurable single-word search,
  modified-click tabs, Backspace history navigation, and Markdown file-link
  opening from local browser previews.
- Added a daily TODO implementation workflow that creates tickets, implements
  and reviews them in sequence, commits approved work, and gates the merge to
  `main` on user approval.
- Added a reusable cross-platform release build workflow and a dry run on
  updates to `main`.

### Changed

- Redesigned the empty Graph and Code views, refreshed Raticode branding and
  application icons, and expanded the studio design tokens.
- Discover project workflows before opening or refreshing a project so newly
  created Rattish workflows appear without restarting the studio.
- Keep assistant conversations pinned only when the reader is already at the
  bottom, grow the composer with its draft, and allow the latest user message
  to be edited and resent from that point in the conversation.
- Run tagged releases through the shared build workflow while keeping release
  publication limited to version tags.

### Fixed

- Fixed workflow deletion so source tabs, previews, and recent-file entries are
  cleared while the terminal and Code workspace remain available after the last
  workflow is removed.
- Fixed the file explorer so it reveals the active file through nested folders,
  scrolls it into view, and omits paths deleted from the working tree.
- Fixed integrated-browser focus restoration, overlapping menu and dialog
  detection, stale session events, owner cleanup, failed navigation recovery,
  and shortcut handling when an embedded page is unavailable.
- Fixed deleted-path inspection and update checks so expected errors return
  usable state instead of rejecting desktop requests.

## 0.2.1 - 2026-09-01

### Added

- Added IDE start actions for opening a project, file, or browser without an
  active workflow.
- Added diff controls to rendered HTML, Markdown, and SVG previews, including
  whitespace-only change detection.
- Added a source-control history refresh action with background loading and
  request coalescing.

### Changed

- Remember the last active Git worktree for each recent project and keep the
  main project root as the single recent-project entry.
- Keep editor, browser, and assistant sessions alive while switching projects,
  worktrees, and panes.
- Changed the default integrated-browser shortcut to `Ctrl+J`.
- Limited local Vosk speech transcription to supported non-macOS platforms.

### Fixed

- Fixed recent-project reopening, Windows path grants, missing worktree cleanup,
  active-worktree identification, and stale Git worktree registrations.
- Fixed workflow deletion so it waits for pending saves, removes registered
  workspaces, and handles read-only files on Windows.
- Fixed file opening, tab persistence, editor focus during autosave, sticky
  project-root navigation, and Monaco word deletion.
- Fixed terminal `Ctrl+Shift+V` duplicate pastes and `Ctrl+Backspace` word
  deletion.
- Fixed commit hash copying, source-control refresh behavior, and stale header
  counters.
- Fixed macOS packaging when Vosk is unavailable and updated the Linux browser
  regression test for the current project-actions menu.

## 0.2.0 - 2026-09-01

### Added

- Introduced Rattish as the workflow authoring language, with a formal grammar,
  lexer, parser, compiler, formatter, semantic validation, diagnostics, and a
  versioned JSON intermediate representation.
- Added machine-readable contracts for providers and every supported Rattish
  node, plus conformance fixtures and schemas for ASTs, compiled workflows,
  run records, diagnostics, metadata, and workspace registries.
- Added Rattish runtime support for local bindings, interpolation, structured
  outputs, explicit routing, cycles, joins, retries, timeouts, cancellation,
  public workflow interfaces, and nested workflow execution.
- Added project-based workflow storage under `.raticode`, portable workflow
  bundles, metadata files, ignore rules, project labels, and workflow discovery.
- Added a Monaco code workspace with Rattish diagnostics, graph and code view
  switching, file tabs, project file management, and native file explorer
  actions.
- Brought graph editing, node inspection, workflow settings, approvals, run
  controls, and timeline inspection to Rattish workflows.
- Added an integrated terminal, browser, and problems panel, with project-scoped
  terminal groups, browser previews, and configurable keyboard shortcuts.
- Added Git status decorations, deleted-file visibility, commit history, diff
  previews, file preview tabs, split editors, and rendered previews for Markdown,
  HTML, SVG, images, and PDFs.
- Added persistent application settings for appearance, editor behavior, terminal
  behavior, audio devices, data storage, motion, and command keybindings.
- Added assistant file and image attachments, pasted screenshots, local voice
  transcription, GitHub-flavored Markdown, interactive file links, and code-copy
  controls.
- Added reviewable assistant change summaries with live file diffs, shell and edit
  traces, elapsed time, and guarded undo and redo actions.
- Added crash recovery screens with reload, reset, diagnostic copy, and issue
  reporting actions.
- Added `gof rattish docs` and bundled the Rattish authoring documentation, schemas,
  contracts, and workflow-builder skill in packaged installs.

### Changed

- Renamed the user-facing application to Raticode.
- Made Rattish source files the editable workflow definition while compiled IR
  and run artifacts remain internal implementation details.
- Moved workflow organization from a global workspace model to project folders.
- Discover and register existing Rattish workflows when a project opens, including
  projects that do not yet contain a workflow.
- Store compiled artifacts, run logs, and agent memory inside each registered
  workflow directory, with migration from the previous application-data layout.
- Scope assistant threads and file access to their selected project, while keeping
  Code project selection independent from Graph workflow selection.
- Changed the project license from Apache-2.0 to AGPL-3.0-only and updated release
  metadata and repository links.

### Fixed

- Hardened Rattish parsing, lowering, contract validation, activation lineage,
  cyclic execution, output resolution, and interpolation behavior.
- Fixed workflow switching, editor saving, graph refresh, node inspector focus,
  type changes, approval rendering, and runtime error reporting in the studio.
- Prevented cancelled frontend requests from producing noisy backend broken-pipe
  tracebacks.
- Fixed dirty Rattish edits, stale live-analysis responses, duplicate file tab
  labels, Markdown file navigation, and project-aware editor tab persistence.
- Fixed terminal lifecycle, grouping, clipboard shortcuts, and late session cleanup.

## 0.1.3 - 2026-06-30

### Added

- Added typed workflow parameters, webhook triggers, provider profiles, direct
  API providers, revision history, workflow bundles, and queued runners.
- Added workflow validation with diagnostics and suggested fixes across the CLI
  and desktop app.
- Added resume, rerun, checkpoint, cached-output, and run-history controls.
- Added workflow call nodes with nested execution, validation, planner details,
  and child-run status reporting.
- Expanded the graph editor with undo and redo, canvas groups, node and edge
  editing, grouped input selection, and workflow navigation.
- Added browser-level workflow studio tests and dedicated frontend checks.

### Fixed

- Reduced persisted run data by moving or compacting large prompt, thought,
  input, snapshot, and checkpoint payloads.
- Isolated agent memory between loop items and preserved final outputs when log
  and thought content was truncated.
- Fixed Linux and Windows release builds, frontend test configuration, recursive
  tests, and package version synchronization.
- Improved path-grant checks, toolbar behavior, group opacity persistence, and
  workflow target editing.

## 0.1.2 - 2026-06-25

### Added

- Expanded execution with loops, fan-out controls, concurrent branches,
  start/pass/fail behavior, break handling, run limits, retries, and structured
  node outputs.
- Added file and folder operations, HTTP requests, notifications, approval
  gates, local search and vectorization, prompt files, and common LLM tasks.
- Added agent memory, context compaction, thought streaming, workflow assistant
  threads, and persistent assistant context.
- Expanded CLI workflow editing, planning, health checks, triggers, watches,
  approvals, branch configuration, and provider diagnostics.
- Added secure desktop path grants, file selection and editing, backend failure
  handling, update support, and improved workflow run inspection.

### Fixed

- Improved process-tree termination for stopped and timed-out nodes.
- Fixed agent output preservation, thought truncation, loop execution, node I/O,
  invalid workflow display, and packaged provider CLI execution.
- Made notification and approval failures visible instead of silently ignoring
  them.
- Fixed the frontend test command used by the release.

## 0.1.1 - 2026-06-20

### Added

- Added the original TOML workflow engine with conditional routes, recursive
  execution, concurrent nodes, retries, timeouts, and structured fan-out.
- Added named agents and workflows, background scheduling, file watchers, an
  interactive workflow builder, a terminal editor, and graph rendering.
- Added the React workflow studio and Electron desktop application with workflow
  creation, graph editing, run logs, node status, and assistant chat.
- Added Claude Code and Codex integrations, agent memory, thought capture, and
  workflow assistant tooling.
- Added file and folder resources, local file operations, HTTP and LLM utility
  nodes, workflow import controls, and desktop file management.
- Added standalone CLI and desktop packaging for Linux, Windows, and macOS.

### Fixed

- Kept empty or invalid workflow files visible so they could be repaired.
- Fixed workflow deletion cleanup, run stopping, assistant state, prompt-file
  selection, agent input handling, loop outputs, and node status updates.
- Improved desktop backend IPC, update checks, release packaging, and workflow
  data isolation in tests.
