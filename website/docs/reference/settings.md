---
title: Settings
description: Find application, provider, device, memory, and editor settings in Raticode.
pageClass: docs-layout
---

# Settings

Open Settings from **Help > Settings**, the gear (**Open settings**) in the toolbar, or `Mod+,`. **Reset all settings** restores the defaults.

*New in Raticode 0.8.0.* If Raticode can't save settings on this device, a warning appears below **Search settings**. Your changes apply only to this session. You can keep editing. Choose **Retry** to save your latest changes before you reload or quit. The warning clears when a retry or a later edit saves successfully.

*Changed in Raticode 0.8.0.* When editing a field such as **Home page** or **Worker limit**, press `Enter` or leave the field to save. Press `Escape` to restore the saved value, then `Escape` again to close Settings. Leaving a number blank keeps its previous value. To switch **Worker limit** to **Auto**, type `0`.

Search across categories by name or description. For example, **Font size** shows both the Editor and Terminal controls. Type a category such as **Appearance** or a group such as **Chat and threads** to see all its settings. You can also search for **data directory** to find **Data folder**.

*New in Raticode 0.8.0.* Search for **Phone** to see pairing setup and the controls for a paired phone. If you have an active invitation, **Cancel invitation** opens the matching phone or computer setup. Searching doesn’t cancel the invitation.

*New in Raticode 0.8.0.* Search for **Fallback providers** or **Allowance use** and follow the link to [the current Rem's settings](../rem/rems.md#each-rem-s-settings).

<AppScreenshot name="settings-browser" eager caption="Settings lists its categories on the left. Search at the top finds a control in any of them." />

## Categories

| Category | What's there |
| --- | --- |
| General | **Data folder**, initial sidebar, file autosave, **Check for updates** (on startup and, from 0.5.5, every 10 minutes; a newer version shows an **Update** button next to the check button), **Notify me when Raticode is in the background**, **Show what needs you on the app icon** (on by default; puts the count of [things that need you](../rem/home.md#what-needs-you-outside-the-side-pane) on the dock or taskbar icon, while Rem's sidebar badge stays either way; on Linux only docks that support LauncherEntry show it; new in 0.7.0), and **Delete archived threads** after 7, 30 or 90 days |
| Devices | Microphone and level, **Dictation** (press or hold), **Send after dictation**, **Dictate to Rem from any app** (off by default), **Show Rem your screen** (off by default), **Speech recognition**, **Workflow shortcuts** (run a workflow from any app with a key), and paired phones and computers once pairing is on. See [dictation](../rem/attachments.md#dictate-a-message), [dictating from any app](../rem/attachments.md#dictate-from-any-app), [showing Rem your screen](../rem/attachments.md#show-rem-your-screen) and [pairing](../mobile/pairing.md). |
| Computers | *New in 0.6.0.* Your computers in order, this computer's **Worker limit** (0 is Auto), and where Rem runs its work. See [Where work runs](../rem/home.md#where-work-runs). |
| Appearance | **Color theme** and **Reduced motion**. The startup screen, the window behind the app and the Browser's own window use the color theme you last had, or the system's on a first start (new in 0.7.0). Report styling is under Memory. |
| Editor | Font size, line height, tab size, word wrap, minimap, autosave delay, and whether Markdown and HTML open in preview or edit mode. See [editors](../studio/editors.md). |
| Browser | **Default browser for new tabs**, **Default web browser** (make Raticode the system's browser, from 0.6.0), **Links from other apps open in**, a section per browser including **Raticode (gecko) > Let Rem use Raticode (gecko)**, home page, search URL, downloads, and what Rem may do in the browser. See [Browser](../studio/browser.md). |
| Terminal | Shell, font, cursor and scrollback. See [terminal](../studio/terminal.md). |
| Providers | From 0.6.0, two parts: **Coding apps**, then **For workflows only** (local model servers and classification models, folded with a one-line summary). Enabled providers, executable overrides, [which models show in model menus](../rem/providers.md#hide-models-from-menus), defaults, and **Refresh providers**. See [provider setup](../setup.md). From 0.5.5, **Classification models** holds the [Jev](../workflows/jev.md) key, its on/off switch and **Check key**. **Local model servers** adds, checks and removes [local model server](../setup.md#local-model-servers) profiles for workflow agent nodes (from 0.5.5). |
| Secrets | *New in 0.8.0.* Every [workflow secret](../workflows/inputs.md#save-a-secret) saved on this computer, with **Replace**, **Remove** and **Add secret**, and on a headless backend the read-only secrets folder list. Workflows, MCP servers in Rem's list and local model servers read these secrets. Search finds it under secret, key, API key, token and keychain. |
| Usage | Remaining allowances, with a card per provider account and its weekly pace, **Limit alerts** (80% and 95% by default), **Tokens in Raticode** and **Cost at API prices**. See [usage](../rem/usage.md). |
| Rem | Folding groups, so the page stays short: only **Rems** is open at first, and each folded group's header says what it's set to. Searching unfolds every match, and a link into Settings › Rem unfolds the group it points into. **Rems** lists [every Rem](../rem/rems.md) with **Add a Rem**; a Rem's name opens its settings pane. Each Rem's own settings (self-work, max threads, backlog pulling, **Approve its own backlog tickets**, **Limits**, **Allowance use**, self-work's **Accounts**, its projects, and an added Rem's name, picture, models and accounts) are no longer here: they're in [its settings pane](../rem/rems.md#each-rem-s-settings) in the Rem plugin, opened with the gear at the top of Rem's chat, and one line here opens it. Each project's objectives and level of effort are in the Rem plugin's side pane. Settings › Rem no longer shows self-work's latest report. *New in 0.7.0.* **Models and accounts** has the provider, model and effort for new threads and for Rem's chat, and **Accounts** (which provider account Rem's work uses). **Chat and threads** has default scope, default resources, thoughts, the avatar and **Tidy voice messages**. **Commits and landing** has commit messages including **Remove Co-authored-by lines**, **Landing**, and **Check UI changes from screenshots**, off by default (see [UI changes are checked from screenshots](../rem/home.md#ui-changes-are-checked-from-screenshots); *new in Raticode 0.7.2*). **Advanced** has **Queue tests and builds**. See [Rem's home](../rem/home.md). |
| Memory | Second Brain, conversation archive, **Purge archive copies** (Never by default, or 7, 30 or 90 days after deletion), report output and report themes |
| Developer | The application log, diagnostics, and **Feature Preview** switches for experimental features (phone and desktop pairing, Second Brain, Posts, [RT Computer Use](../rem/computer-use.md)) |
| Layout | Arrangement, which side the project and Rem panes sit on, what the Rem pane shows (threads or Rem's home), terminal location, startup panes, pane sizes, **Compact window width** and **Reset layout**. A window narrower than **Compact window width** (1000 px by default; 0 turns it off) shows one side pane at a time, laid over the main view with a close button beside it. The window can shrink to 640×480, half of a 1280-wide screen, for side-by-side snapping (new in 0.7.0). The window reopens at its last size and place, maximized only if you left it maximized; the first start opens maximized. A window left on a screen that is no longer connected opens on the main screen. On Wayland the desktop may choose where it goes, but the size still comes back (new in 0.7.0). |
| Plugins | Which plugins show in the plugin rail, their order, and **Lock plugin order**. Hiding **Browser** removes its icon; links, Rem's tabs and `Ctrl+J` still open it. |
| Keybindings | Assign, clear or restore shortcuts. See [shortcuts](./shortcuts.md). |

**Speech recognition** uses the built-in recognizer on macOS, and on Windows until the offline model is downloaded. It has **Test speech recognition** on macOS and **Download offline model** (about 475 MB) for the offline model. See [speech recognition](../rem/attachments.md#speech-recognition).

Some settings depend on your platform, Feature Preview switches and installed providers. Go by the labels in your installed app.

*New in Raticode 0.8.0.* With the RT Computer Use preview on, **Developer > Feature Preview > RT Computer Use** also holds **Auto mode**, **Action limit**, **Stop listening after silence** and **Wake word**. **Stop listening after silence** sets how long live voice keeps the microphone on while you're quiet: 1, 3, 5 or 15 minutes (the default), or never. See [Choose when live voice stops listening](../rem/computer-use.md#choose-when-live-voice-stops-listening). **Wake word**, off by default, starts live voice when you say a word you choose, *computer* unless you change it. See [Use a wake word](../rem/computer-use.md#use-a-wake-word). Your phone can [listen for the same word](../rem/computer-use.md#use-rt-computer-use-by-voice-from-your-pocket).

*New in Raticode 0.8.0.* On KDE Wayland, the same preview offers [Remember KDE access](../rem/computer-use.md#remember-kde-access). It starts off. Turn it on to ask KDE to remember screen, keyboard and mouse access. Turn it off to stop Rem and forget that permission.

## Providers and thread choices

*New in Raticode 0.8.0.* Open **Rem > Models and accounts** to set the provider, model and effort in one row for **New tasks and threads** and another for **Rem chat**. Turning on the [RT Computer Use preview](../rem/computer-use.md#start-live-voice) adds a row for background voice. To set a separate model or effort for chat or voice, choose a provider in that row.

- Provider settings decide which providers, models and permissions are available.
- Each thread's own provider, model and effort picker decides its next turn. Changing the picker doesn't send anything. See [Providers, models and effort](../rem/providers.md).
- Tools belong to the thread too. When a tool is missing, check the thread's shell, web, skills and MCP choices first.

## Memory

- Turn on Second Brain only after choosing a knowledge folder.
- Set an archive folder separately if you want portable copies of conversations.
- **Purge archive copies** removes the archive copies of deleted threads 7, 30 or 90 days after deletion. **Never (keep everything)** is the default. A purge only changes the archive folder: it can't remove copies already in Git commits or other backups. See [Purge archive copies after a while](../knowledge/archive.md#purge-archive-copies-after-a-while).
- **Delete archived threads** under General removes threads from Rem but keeps their archive copies.
- Report format and theme apply to future reports. They don't turn on archiving or change existing files.

See [Second Brain](../knowledge/second-brain.md), [Conversation archive](../knowledge/archive.md) and [Report themes](../knowledge/themes.md).

## Application log

**Settings > Developer** opens on the **Application log**: messages from the desktop app, its backend and phone connections, newest first.

- **Filter:** turn levels (Errors, Warnings, Info, Debug) on or off, pick a source, or search. Debug is hidden until you turn it on.
- Click **Following** to pause. The **Paused** button counts new entries while the list stays fixed. Click it to see the latest 5,000 entries from this launch. If the selected source drops out of the list, the filter returns to **All sources**.
- **Details:** entries with a traceback open to show the rest.
- **History:** **Include earlier launches** adds the end of the log from before this launch. Useful after a crash.
- **Copy shown** copies every entry that matches your filters, as plain text.

### Select entries

Drag across rows, Shift-click to extend, or Ctrl-click (Cmd-click on a Mac) to add or remove a row. From the keyboard, use Shift with the arrow keys to extend, Space to toggle a row, or Ctrl+A to select every row shown.

Selecting a row pauses the list so the entries stay available to **Copy** and **Ask Rem**. Press Escape, click **Clear** or deselect the last row to resume following. If you paused the list yourself, it stays paused until you click **Paused**.

Right-click the selection, or use the bar above the list, to:

- **Copy** the entries as plain text, oldest first, with tracebacks.
- **Ask Rem** about them. Settings closes and the entries are attached to Rem's message box as a text file, with the app version and log path. Add your question; nothing is sent until you send it. Text you'd already typed stays. With the Rem plugin off, the entries go to the open thread. Very large selections keep the newest entries and say how many were left out.

### What the log covers

| Included | Not included |
| --- | --- |
| Desktop app warnings and errors, window crashes, page errors, built-in browser problems, and one `info` line per background notification shown, naming only its kind | Electron and Chromium's own native messages, such as GPU or GLib warnings. They only reach a terminal. |
| Backend messages at every level, with the name of the code that wrote them, and anything else the backend prints, such as a crash before logging started | Problems on the phone that never reach the computer, such as the wrong Wi-Fi network or a firewall blocking the device port |
| Phone and paired-desktop connections: the listener's address, Tailscale changes, sign-ins and disconnects with reason and duration, reconnects, repeated sign-in failures (summarized), and a warning when the computer's address changes while phones still use the old one | Message and conversation content, pairing codes, keys and phone addresses. A phone's address is shown only by kind, such as Tailscale or local network. |

To see native messages on a Mac, quit Raticode and start `/Applications/Raticode.app/Contents/MacOS/Raticode` from Terminal. If the phone times out and nothing appears in the log, check the computer's firewall (on a Mac: **System Settings > Network > Firewall**).

Common credentials are redacted before they're written to the log:

- Bearer and Basic `Authorization` values, and the user name and password in a web address.
- Values of fields named like `token`, `api_key`, `password`, `passwd`, `pwd`, `secret`, `private_key`, `credential`, `cookie` or `session`, in `key=value`, `key: value` and JSON form.
- `Cookie` and `Set-Cookie` header values.
- Keys and tokens with a known prefix: Raticode agent tokens, GitHub, OpenAI, Anthropic, Slack, AWS access key IDs, Google API keys, xAI, Stripe, GitLab, npm and Hugging Face.
- JSON Web Tokens and whole PEM private keys.
- Signature, credential and one-time code values in a web address's query or fragment, such as `X-Amz-Signature`, `X-Goog-Signature`, `sig` and `code`. A plain `exit code=1` stays readable.
- Pairing invitations.

An error can still quote a file path or a value from the failing step, so read diagnostics before you publish them. The log isn't the conversation archive or a full transcript.

### Log files

- The desktop writes JSON records to `app.jsonl` in Electron's logs folder (on a Mac, `~/Library/Logs/Raticode`). Settings shows the exact path.
- Each record has a level (`debug`, `info`, `warn` or `error`) and a source.
- Rotation keeps the current file and three backups of up to 5 MB each.
- The live view keeps the newest 5,000 entries of this launch. If one source writes more than 200 messages in a second, the rest are skipped and an entry says how many.

### Diagnostics

Below the log, the page shows the application and desktop data folders, the log path, runtime versions and backend state. You can open those folders, copy diagnostics, open developer tools or restart the backend. Restarting can interrupt work, so check running turns and runs first. The window stays open while the backend restarts, with your open views as they were, and shows each step: stopping, starting, ready. Turning a Feature Preview on or off restarts it the same way. A Rem task that was running carries on in the same thread once the backend is back (new in 0.7.0). If the backend stops by itself, Raticode starts it again the same way, up to a cap of 3 stops in 10 minutes; at the cap, or when that restart fails, the window offers **Restart backend** and **Open logs** (new in 0.8.0). See [The backend stopped unexpectedly](troubleshooting.md#the-backend-stopped-unexpectedly).

## Change one thing at a time

When something goes wrong, change one setting, check the effect, and note the old value. Don't erase the desktop profile as a first step: it holds working chat state and other preferences.

See [Keyboard shortcuts](./shortcuts.md) and [Troubleshooting](./troubleshooting.md).
