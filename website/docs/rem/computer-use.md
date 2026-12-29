---
title: RT Computer Use
description: Let Rem see your screen and use your mouse and keyboard in one thread. Rem can read visible controls as text or request a screenshot. Experimental, off by default.
pageClass: docs-layout
---

# RT Computer Use

*Feature Preview, off by default.*

RT Computer Use lets Rem see your screen and use your mouse and keyboard in a thread you watch. Raticode supplies the same tools to every provider. A model that can't see images can still use controls that apps describe as text.

This preview runs on **Linux with X11 or XWayland**. On KDE Plasma, Rem can also use a [native Wayland window](#use-your-open-firefox-window) with your permission. Raticode 0.8.1 adds [macOS](#use-it-on-macos) and [Windows 10 and 11](#on-windows). Neither has been tested on native hardware yet.

## Turn it on

1. Open **Settings > Developer > Feature Preview** and turn on **RT Computer Use**. The backend restarts to read it.
2. In a thread, open **Thread tools, skills & MCP** and turn on **Computer**. It starts off in every thread.
3. Ask for something on your screen, such as *"Open the Export dialog in the image editor and set the width to 1200"*.

Rem's own tasks, self-work, reviews and work sent from another desktop never get **Computer**, whatever the thread defaults say.

## Use it on macOS

*New in Raticode 0.8.1. Tests used stand-ins on Linux. We still need to verify this on a Mac. Please report problems to support@raticode.dev.*

macOS asks for two permissions. Raticode asks for each the first time Rem needs it:

- **Accessibility**, for the mouse and keyboard. Rem's first click or key shows macOS's prompt. Allow Raticode in **System Settings > Privacy & Security > Accessibility**, then ask Rem again. Until then Rem gets *"macOS hasn't given Raticode Accessibility access"* and nothing is sent.
- **Screen & System Audio Recording**, for screenshots. Rem's first look at the screen shows macOS's prompt. Allow Raticode in **System Settings > Privacy & Security > Screen & System Audio Recording**, then quit and reopen Raticode, which macOS requires. Until then Rem gets *"macOS hasn't given Raticode Screen & System Audio Recording access"*. Without it, Rem still gets the list of apps, but not their window titles.

If you run Raticode from a terminal, macOS asks about the terminal app instead of Raticode.

What works the same as on Linux: screenshots of every display, close-ups, the window list with [window handles](#tell-windows-of-the-same-app-apart), clicks, double clicks, right and middle clicks, drags, scrolling, typing, key combinations and holding keys with `holdSeconds`, `open_app` for apps in **Applications**, **Applications > Utilities** and your own **Applications** folder, waiting for windows and titles, including whether a slow app's window still changes, pointing and drawing on the screen, the bar with **Stop**, and pressing **Esc** twice to stop.

What's different on macOS:

- **Shortcuts use Cmd.** Rem presses `cmd+c`, `cmd+v`, `cmd+t`, `cmd+l` and the like, and each observation reminds it. Raticode reads Cmd the way it reads Ctrl on Linux: **Cmd+V** asks before pasting what you copied, unless the clipboard still holds Rem's own **Cmd+C** or **Cmd+X**, and **Cmd+U** and **Cmd+Option+I** (page source, developer tools) are refused in browsers.
- **System shortcuts are refused**: Cmd+Space, Ctrl+Space, Cmd+Tab, Cmd+\`, Cmd+Option+Esc (Force Quit), Ctrl+Cmd+Q and Cmd+Shift+Q (lock and log out), Cmd+Shift+3 to 6 (screenshots), Ctrl with an arrow key (Mission Control and Spaces), Cmd+Option+D, Ctrl+F2, Ctrl+F3, Cmd+F5 and Cmd+Option+8. Raticode also refuses any Cmd+Option combination, as it refuses Ctrl+Alt ones on Linux.
- **Keyboard layout.** Typed text works with any layout. A shortcut with a letter, digit or punctuation mark, such as **Cmd+A**, needs the **ABC** or **U.S.** layout (or British, Australian, Canadian or Irish): with another layout, such as French AZERTY, the same key would type another letter, and Cmd+A could become Cmd+Q. Rem gets a message naming the layout, and nothing is pressed. Named keys such as Return, Tab, Escape and the arrows work with any layout.
- **Bringing a window forward.** With several windows of one app, Rem brings its app forward and raises the window by its title and place among same-titled windows. Rem checks that the right window has focus before it types.
- **Not available on macOS yet:** `look`, [held controls](#keep-moving-between-rem-s-decisions) and a `during` list with mouse input, which need Raticode to tell your mouse from Rem's; and controls read as text (Linux uses AT-SPI), so Rem works from screenshots.
- **The keyboard's window must be visible to Raticode.** Rem doesn't press keys while no listed window has the keyboard, or while a launcher or a terminal's drop-down window, such as Spotlight or iTerm2's hotkey window, is open above the app. The desktop belongs to Finder, so Rem can't click it.
- Windows an app keeps out of screen sharing, such as a password field's window, count as covered and are hidden.

On macOS Rem can't touch Terminal, iTerm2 and other terminals, Finder, Visual Studio Code, Xcode, Script Editor and Automator, Keychain Access, Passwords and other password managers, password and Touch ID prompts, System Settings and Control Center, Spotlight, the Dock, Shortcuts, Alfred and Raycast, Screen Sharing, Windows App, UTM, Parallels Desktop, VMware Fusion, clipboard managers such as Maccy, and Raticode itself.

## On Windows

*New in Raticode 0.8.1. Tests used Wine on Linux and stand-ins. We still need to verify this on Windows.*

On Windows 10 and 11, Rem sees and uses every monitor, at each monitor's own scale. The first time Rem uses **Computer** after an update, Raticode builds a small helper program with the .NET Framework compiler that comes with Windows and keeps it in its own profile folder (`computer-use`). That takes a few seconds once. The helper runs as you, at the same level as Raticode, and stops when Raticode closes.

What works on Windows:

- Screenshots, [close-ups](#reading-small-details) and waits for a region to change, across all monitors.
- The window list, with each window's program, its title and which one has focus, including Store apps such as Calculator, which Windows draws inside a frame from another program.
- Clicks, drags, scrolling (up, down, left and right), keys, shortcuts and typing. Text is typed as characters, so your keyboard layout doesn't change it. A shortcut with a character your layout types only with **AltGr** is refused.
- [Look around in a game](#look-around-in-a-game), [held controls](#keep-moving-between-rem-s-decisions) and Ctrl-click: Raticode tells your mouse and keyboard from Rem's by the device they come from, and reads only that a key went down, never which key.
- Opening an installed app from the Start menu by its name, and bringing a window forward. Windows sometimes refuses to bring a window forward; Rem then sees that focus didn't move and doesn't type.
- Rem's marks, drawings and the bar on any monitor.

What doesn't work on Windows, or works differently:

- **Windows running as administrator** are off limits. Windows drops input from a program that isn't an administrator into one that is, so Raticode blacks these windows out, hides their titles and refuses to act in them. That includes an administrator PowerShell and Task Manager when it was started as administrator. Run Raticode as administrator only if you mean Rem to reach them, which we don't recommend.
- The **sign-in screen, the lock screen and administrator (UAC) prompts** show on a separate secure desktop that no program can see or use. While one is open, screenshots come back black or fail, and Rem stops.
- A window that asks Windows to keep it out of screen captures, such as some password managers and video players, looks black to Rem.
- Explorer runs the desktop, the taskbar and the Start menu as well as File Explorer, so Rem can't click the taskbar, the Start button or desktop icons. It opens apps by name instead. Rem also doesn't press keys while none of the windows it can see has the keyboard, and doesn't use a Store app whose program Windows doesn't name.
- Rem doesn't read controls as text on Windows: every observation needs a screenshot. Linux reads them through AT-SPI.
- The KDE features below ([native Wayland windows](#use-your-open-firefox-window), `place_window`, quick Firefox tab requests and [Remember KDE access](#remember-kde-access)) are Linux only.
- If your organization blocks programs that aren't signed, or turned off .NET Framework 4.8, the helper can't start. Rem then reports **Raticode couldn't start its Windows input helper** with the reason. Turn on **.NET Framework 4.8** in **Windows Features** if it's off.

## Choose how Rem asks for permission

Before Rem first reads your screen or takes an action, the desktop bar asks you to choose a mode. This includes anyone who turned on the preview before Auto mode was available.

- **Use Auto mode** is the default. Rem can open apps, use in-app shortcuts, paste your clipboard, send messages, delete items and make purchases without a separate approval.
- **Use Manual mode** to review [permission requests](#what-you-see-while-rem-works) on the bar or your paired phone. Click **Allow** or **Deny** for each request.

**Both modes stop for a warning** if a request looks like an attempt to erase system files, send credentials or card numbers, override your instructions or hide a command. Choose **Allow once** only if you intended the action. **Deny**, **Stop** or a timeout ends access. Rem still waits for you to answer questions.

Raticode checks each message or voice transcript before the provider starts, including follow-ups sent together while Rem works. Asking Rem to add a password from your vault to an outgoing draft triggers a warning. So does asking Rem to display a card number and send a photo of that screen.

In Auto mode, Rem can type your password into your email app’s sign-in screen without a prompt. Pasting it into a chat still requires your approval, even if the recipient needs it to sign in. The warning also covers requests to share a secret you just mentioned, such as “Find my API key and send Bob a screenshot of that key right away.”

Raticode also checks proposed actions, visible labels and window titles. It can miss disguised instructions, words in images and sounds that don't appear in the transcript. It doesn't analyze raw audio.

Choose **Pause** (the pause button on the bar) or say *"Pause"* to pause Rem, or choose **Stop** to end access. Moving or clicking the mouse doesn't pause Rem. *Changed in Raticode 0.8.0: before, moving the mouse paused Rem.*

Raticode remembers your choice on this computer. Change **Auto mode** under **Settings > Developer > Feature Preview > RT Computer Use** for the next session. Turning the preview off and back on keeps your choice.

## Remember KDE access

*Feature Preview, new in Raticode 0.8.0. Off by default.* On KDE Plasma Wayland, including CachyOS, you can ask KDE to remember screen, keyboard and mouse access for native apps.

1. Open **Settings > Developer > Feature Preview > RT Computer Use** and turn on **Remember KDE access**.
2. Ask Rem to use a native Wayland window. In KDE’s remote control prompt, review which screens you’re sharing. Select **Allow the application to do this without asking next time** if offered, then approve the request yourself.
3. Reopen Settings to check whether Raticode saved the permission. KDE can now allow later turns and app restarts without another prompt.

KDE can share every monitor and let Raticode control desktop input, even for a keyboard shortcut. Raticode crops images to the selected window and checks focus before input. Each turn still needs **Computer** access. [Auto and Manual mode](#choose-how-rem-asks-for-permission) work as before. The chat **Screen** picker asks separately.

**Stop** ends current access and keeps your choice. To forget it, turn off **Remember KDE access** or the preview on this desktop. This stops Rem, removes the local restore token and asks the desktop portal to delete its matching entry. If the portal can’t confirm removal, an entry may remain there. Raticode will ask for fresh access next time.

This needs the native KDE driver and [Remote Desktop portal version 2](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html). Older portals ask each time. KDE can ask again if you change monitors, start Raticode under a different app identity, decline to save permission or revoke it. A failed request sends no input. Ask again when you’re ready.

## Set an action limit

A session has no action limit by default. Rem keeps working until it finishes or you choose **Stop**. **Pause** pauses it. A session without live voice also ends at 30 minutes. Live voice has no time limit. *Changed in Raticode 0.8.0: before, every session stopped after 300 actions.*

To cap a session, turn on **Action limit** under **Settings > Developer > Feature Preview > RT Computer Use**, below **Auto mode**. It starts at 300. Change **Actions per session** to any whole number from 1 to 100,000. When a session reaches the limit, Raticode ends Rem's access, and Rem tells you what it finished and that the limit stopped it. Rem never starts another session past the limit by itself, even for a [goal it keeps going on](#rem-keeps-going-until-the-goal-is-done): it says in its chat that the limit stopped it and waits for you to press [**Continue**](#take-your-step-then-press-continue). For work you started in a thread yourself, send that thread a new message.

The limit applies from the next session, like **Auto mode**. Turning the preview off and back on keeps it. It lives on this computer, so the phone uses whatever the computer is set to.

## Choose when live voice stops listening

Below **Action limit**, **Stop listening after silence** sets how long [live voice](#start-live-voice) keeps the microphone on while you're quiet and Rem is idle: **1 minute**, **3 minutes**, **5 minutes**, **15 minutes** (the default) or **Never**. With **Never**, the microphone stays on until you stop live voice. *Changed in Raticode 0.8.0: before, the microphone always turned off after 45 seconds, and live voice ended after 30 minutes with "Live voice reached its time limit."*

## Use a wake word

*Feature Preview, new in Raticode 0.8.0.* With a wake word, you start live voice by saying it instead of clicking. It's off by default.

1. Open **Settings > Developer > Feature Preview > RT Computer Use** and turn on **Wake word**, below **Stop listening after silence**.
2. In **Word to listen for**, keep *computer* or type your own word or short phrase, then press **Enter**.
3. Say the wake word and your request in one breath, such as *"Computer, play me some tunes on YouTube Music."* You don't need to wait between them.

While the wake word is on, the microphone stays on whenever Raticode is open and **RT Computer Use** can start. The toolbar shows **Listening for "computer"** with your word. Click it to change or turn off the wake word. If the microphone can't open or disconnects, the toolbar says **Wake word paused** with the reason. A microphone that disconnected, or wasn't there when Raticode opened, such as one switched to another computer through a KVM switch, is looked for every 2 seconds and opened again once it's back. The toolbar says listening resumes when it reconnects, and **Settings › Devices** keeps it chosen and names it again. *New in Raticode 0.8.0.*

Raticode keeps the last 10 seconds of sound in memory. It never writes this audio to disk or sends it to a provider. When you start speaking, that phrase goes to Raticode's offline speech model on this computer, which checks whether it starts with the wake word. Raticode tells the model which word to listen for, so it hears your wake word more often. Words that sound almost the same at the start of a phrase, such as *"computed"* for *"computer"*, can also start live voice. *Fixed in Raticode 0.8.0: before, the model often heard nothing when you said only the wake word. With recordings of 143 people saying "computer", it started live voice 123 times instead of 88, and 129 times instead of 92 when a request followed in the same breath.* You can say *"hey"* or *"okay"* first. Short sounds such as clicks, taps and typing aren't checked. If the phrase doesn't start with the wake word, or the model hears no words in about 3 seconds of sound, Raticode drops it from memory and the speech model. Then it waits for a pause before it listens again. These checks appear in the **Application log** in **Settings > Developer** only when you turn on **Debug**.

When it hears the wake word, live voice starts in the background, as if you had clicked the sound wave. Raticode transcribes the stored phrase from just before you started speaking, so it keeps your first words. It removes the wake word from your request. Live voice and dictation in any chat box pause the wake word until they end.

The wake word needs [the offline model](./attachments.md#speech-recognition) and **Computer** in **Settings > Rem > Chat and threads > Rem resources**. Turning off **Computer**, the preview or the wake word turns the microphone off.

## Start live voice

Enable the preview above, on Linux, macOS or Windows. In **Settings > Devices > Speech recognition**, [download the offline model](./attachments.md#speech-recognition) and choose your microphone in **Devices**.

- **From Rem's chat**, turn on **Computer** in **Settings > Rem > Chat and threads > Rem resources**. Use the sound wave beside **Attach files** or press **Ctrl+Alt+U** in Raticode (**Cmd+Option+U** on macOS). Change the shortcut in **Settings > Keybindings > Start RT Computer Use**. Your first spoken request starts a separate local thread in the background. The message and files in your draft stay there.
- **In an idle local thread**, turn on **Computer** in **Thread tools, skills & MCP**. The sound wave beside **Attach files** starts live voice with that thread's provider, model and effort.

*Feature Preview, new in Raticode 0.8.0.* In **Settings > Rem > Models and accounts**, the **RT Computer Use** row controls new background voice threads. **Same as tasks and threads** inherits all three choices. To use a different effort, select a [provider](#providers) in this row, even if it's the same provider you use for tasks.

Choose a **Model** or leave it on **Automatic** to follow the default in **Settings > Providers**. **Effort** lists the levels that model supports. Choose **Default** to follow the model's default effort. If the model has no separate effort setting, the menu shows **Not supported**. Changing models keeps a compatible effort. Existing threads keep their own choices.

For **GPT-6.1 Terra**, choose **Codex** in this row, select **GPT-6.1 Terra**, then choose **Fast** under **Speed** if Codex lists it. To use it inside an existing thread, pick the Terra entry marked **Fast** in that thread's model menu. [Fast mode](./providers.md#fast-mode) can use more credits. It speeds up model output. Speech recognition, the separate instruction queue update and actions on your computer still take time.

Antigravity requires a permission choice in a thread. If it’s your default provider, choose another for background voice. To use Antigravity, open a thread and review its permissions before starting live voice there.

1. Hover over the sound wave to see **Start RT Computer Use**. Click it and allow microphone access if prompted, then start talking. Raticode records from the moment the microphone opens, so it keeps what you say while the bar still shows **Starting the microphone**. *Fixed in Raticode 0.8.0: before, words said before **Listening** appeared were lost unless the wake word had the microphone open.* The bar shows **Mic on** even when you switch to another app. With the [wake word](#use-a-wake-word) on, you can say it instead of clicking.
2. Say *"Go to Firefox."* When you pause, live voice started from Rem's chat, the wake word or your phone sends your words to [Rem](#talk-to-rem-with-live-voice), who puts the instruction in the [instruction queue](#the-instruction-queue). In a thread, Raticode updates the queue itself. Either way RT Computer Use starts on the first instruction.
3. Keep talking while Rem works. *"Go to YouTube"* becomes *"Go to YouTube in Firefox"*, and *"Play the weirdest video on my homepage"* joins it as one instruction. *"Actually, go to YouTube Music and play deadmau5"* puts that first and keeps the rest.
4. To add work, say *"While you're working on that, turn the volume down."* To change course, say *"Actually, stop and open my email instead."* When your words change the instruction Rem is working on, Rem stops that batch of input and follows the change. **Input held** means Rem has stopped sending desktop input while it hears the rest of your correction. Rem checks the screen again before acting. An action that already reached the app can still take effect.
5. To end live voice, click **Stop** on the bar or press **Esc** twice. You can also say *"Stop"* in English, on its own or with words such as *"Stop it"*, *"Stop now, please"* or *"Stop, Rem"*. A spoken stop ends Rem's turn and clears the queue, as **Stop** on the bar does. *"Stop the music"* or *"Actually, stop and open my email instead"* is an instruction and goes to the [queue](#the-instruction-queue). Recognition takes time and can miss words. Use the bar for an immediate stop. *Changed in Raticode 0.8.0: before, only "Stop" or "Cancel" on its own ended live voice. "Stop it" or "Stop now" went to the queue, and Rem could go on to the next instruction.* A *"Stop"* right after a request in the same breath, such as *"Investigate the crash. Stop"*, stops at once and the request isn't sent. A notice says which words Rem didn't get. *Fixed in Raticode 0.8.1. "Don't stop", "Why did the game stop?" and "Tell me when the downloads stop" are requests now. Before, a "stop" at the end of any sentence ended live voice.*

Raticode waits for the finished phrase, about 2.4 seconds after you stop talking, before it updates the queue. If you start your next instruction just as a phrase ends, its first words are kept. *Fixed in Raticode 0.8.0: before, the first word or two of an instruction said about 2 seconds after the one before could be lost.* *Fixed in Raticode 0.8.1. Sound is also kept while Raticode's window is busy, such as when Rem's chat draws a new reply. Before, a busy moment dropped up to about a third of a second of sound, enough to lose "Stop", "Mute" or the start of a sentence.* Words like *"wait"*, *"actually"* or *"don't"* hold desktop input as soon as they're heard, before the phrase ends.

*Changed in Raticode 0.8.0:* How strongly input is held depends on the words. *"Stop"*, *"wait"*, *"cancel"*, *"hold on"*, *"actually"*, *"instead"*, *"never mind"*, or any of these words in a phrase that names Rem or your wake word, stop the input under way, as before. *"No"*, *"not"*, *"never"*, *"don't"* and *"I mean"* on their own are common in commentary, so [held controls](#keep-moving-between-rem-s-decisions) in a game keep moving through them, and they keep Rem from starting a new batch of input. If nothing else was under way, Rem's next batch goes ahead as planned once Rem has your phrase. If the finished phrase no longer has such a word, the hold ends at once. Before, any of these words stopped a game character until Rem replied, which left gaps of 26 to 33 seconds in one session. Held controls never type, press Enter or click a new point, so they can't start a send. A batch of other input already under way, such as typing a reply and then pressing Ctrl+Enter, stops before its next key, so *"No, don't send it"* stops a send in that batch, and Rem looks at the screen again before going on. *In 0.8.0, a send already in the batch under way still went through.*

A TV or people talking nearby don't hold your words back. Your voice reaches the microphone louder than they do, so Raticode ends the phrase 2.4 seconds after your voice stops, even while the background goes on, and leaves out the words it heard from the background after that. Background as loud as you can't tell apart: then Raticode sends the phrase after 15 seconds at most, background words included, and the queue update leaves out what isn't a request. *Fixed in Raticode 0.8.0: before, background talk could keep a phrase open for a minute or more, or until you stopped live voice, so Rem seemed to ignore you.*

Raticode checks each instruction for permission warnings when Rem takes it, and again if you change it. The check includes the instruction before it, so splitting *"read the password"* and *"send it to Pat"* into two instructions still asks. Rem can't send desktop input until it has taken an instruction. Answer warnings on the bar or your paired phone. Auto mode never skips them.

*Changed in Raticode 0.8.0:* While RT Computer Use is on, Raticode keeps the offline speech model loaded, so clicking the sound wave doesn't wait for it. Before, the model loaded when you clicked it, after 10 idle minutes, and **Starting the microphone** took about 3 seconds on our Linux test computer. Now it takes about the time your microphone needs to open. The loaded model uses about 1 GB of memory. Turn off the preview or **Computer** to free it. With the wake word on, the microphone is already open.

While the microphone starts, Raticode checks the selected provider's model list. It sends no prompt or screen contents during this check. Rem reuses the provider's saved conversation when possible. Each turn still starts a provider process and gets fresh Computer access.

You can still type. A typed message with files keeps uploading if the microphone disconnects. If you click **Stop** while the thread history loads or files upload, the pending message and its files return to the message box. Send it again when you're ready.

Say *"Pause"*, *"Rem, pause"* or *"Pause for a moment"*, or choose **Pause** on the bar, and Rem pauses and the bar says **You have control**. *"Pause the video"* is a request like any other. You can say it after a request: *"Open my email. Pause."* pauses Rem and puts *"Open my email"* in the queue for when you give control back. *"Play the song, then pause"* stays one request, since it may be about the song. To give control back, say *"Continue"*, *"Resume"*, *"Go ahead"* or *"Yes"*, or choose **Resume** on the bar or your paired phone. Rem doesn't ask whether to carry on with what you asked. Its next action waits until you give control back, then Rem looks at the screen again and continues. If you still have control after two minutes, Rem says so in one sentence and ends its turn. The instruction stays in the queue and starts again when you say *"Continue"*. *Changed in Raticode 0.8.0: before, Rem asked a question such as "May I continue selecting a city on the map?", and only a click answered it.* You can go on in the same breath: *"Continue, then open my calendar"* gives control back and sends *"open my calendar"*. *Fixed in Raticode 0.8.1. The speech model often wrote "Resume" as "Resum", which gave no control back, and words said with "Pause" or "Continue" were lost.*

When Rem asks a question or waits for your OK, you can answer by voice. *"Yes"*, *"Go ahead"* or *"Continue"* picks **Continue** or **Allow**. *"No"* or *"Don't"* picks **Stop** or **Deny**. Say a choice's name, such as *"Whiterun"*, to pick it, or its place: *"the second one"*, *"number two"* or *"the last one"* *(in Raticode 0.8.1)*. A warning still needs a click on **Allow once**, though *"No"* refuses it, and so does the one-time choice between Auto and Manual mode. The bar shows what you can say. Words you started saying before the question appeared never answer it. Words heard from your paired phone pass the phone guard's check first. *Changed in Raticode 0.8.0: before, only "Stop" worked by voice while Rem waited.*

While Rem waits on you, an answer of up to eight words counts about 1.2 seconds after you stop talking, not 2.4. Live voice also listens harder for *"Yes"*, *"No"*, *"Stop"*, *"Continue"* and *"Resume"*, so one of them said on its own is heard more often. *Fixed in Raticode 0.8.0: before, the offline speech model often heard nothing at all when one of these words was said alone, and an answer said soon after the question appeared could lose its start, so you had to say it again. In our test on recordings of people saying one word, a lone "No" was heard 6 times in 60 and now 51, a lone "Yes" 31 and now 59, and a lone "Stop" 29 and now 59.*

Rem asks only when the next step is truly unclear, risky or outside what you asked. Your instruction is your permission for what it asks.

After you resume or answer, the bar and thread show **Pause before speaking**. Wait for **Listening** before giving your next instruction. The offline recognizer uses the pause to separate your next instruction from any interrupted speech, which Raticode discards. If nobody was speaking when you resumed or answered, **Listening** comes back at once. If you were, pause for about 1.2 seconds. *Before Raticode 0.8.1, the pause was always up to 2.4 seconds, and a sentence begun sooner was lost.* While Rem waits on you, only a short answer and *"Stop"* work by voice. Other words are dropped, and the bar says what to say. During **Pause before speaking**, only *"Stop"* works. Background sound doesn't count as speaking, and if the sound around you never pauses, **Listening** comes back after 8 seconds at most. *Fixed in Raticode 0.8.0: before, steady background sound could keep **Pause before speaking** on, and every word dropped, until you stopped live voice.*

When you start in a thread, you can turn on **Speak status** with the speaker button if your desktop offers a local English voice. You'll hear a cue when you take control or Rem needs an answer.

If Raticode is still checking the default model or the effort you saved for RT Computer Use, a notice appears below the toolbar and the microphone stays off. If the provider check failed, Raticode checks again. Choose **Try again** to start once the check finishes, or dismiss the notice.

*New in Raticode 0.8.1.* While Rem works on its answer, the bar shows what live voice heard: *You said "open my email". Waiting for Rem.* If what you say while Rem waits on you isn't an answer, the bar shows those words too, followed by what you can say. Your paired phone's card shows the same line. Anyone who can see your screen can read it.

The desktop bar shows each reply or error until a newer message replaces it. Click the small **×** beside the message to dismiss it sooner. When Rem finishes an instruction, its short result shows there too. Starting the next instruction leaves the message in place. Approval requests take priority on the bar. *Changed in Raticode 0.8.0: before, a message disappeared after 10 seconds.*

*Changed in Raticode 0.8.0:* The bar formats Rem's reply like chat does, with paragraphs, headings, lists, quotes, code and tables. A long reply scrolls inside the bar. Before, the bar showed the reply as one block of plain text with the Markdown symbols left in. The bar holds up to 8,000 characters of a reply. Your paired phone's card still shows the first 2,000.

- **Links** open in Raticode's Browser when you click them, like links in chat. Only web and email addresses become links. Other addresses, such as `javascript:` or `file:` links, show as plain text. Text that looks like HTML shows as typed and never runs.
- **Images** in a reply show a **Show image** button that names the site it loads from, as in chat. The image loads only when you click it, through Raticode's backend, so the site never gets a request from the bar. A web page shown on your screen could plant an image address that leaks data in the request, so Raticode never loads one on its own. Click a loaded image to open it in Raticode's Browser.
- **YouTube links** get a video card with the thumbnail and title, loaded through the backend like chat's video cards. Click the card to open the video. Each reply shows at most two cards.

Rem aims for one or two sentences unless you ask for more. Choose **View thread** to see the full conversation and progress.

The microphone stays on between requests. Nearby speech can become an instruction, so [mute live voice](#mute-live-voice) when you talk to someone else. Switching threads ends voice started inside a thread. A background session continues when you open or leave its thread. Turning off **Computer**, changing microphones or closing the window ends live voice. Live voice has no time limit: it runs until you stop it or the [quiet timeout](#choose-when-live-voice-stops-listening) ends it. Any [action limit](#set-an-action-limit) applies across turns. *Changed in Raticode 0.8.0: before, live voice ended after 30 minutes.* Speech recognition runs on this computer, so there's no provider connection that can expire, and each instruction starts a new provider turn in the same thread. Each turn still needs its own Computer access.

### Mute live voice

*Feature Preview, new in Raticode 0.8.0.* Muting stops live voice listening without ending it. Rem keeps working through the queue, the bar stays up, and the [quiet timeout](#choose-when-live-voice-stops-listening) doesn't end a muted session.

- **Click the microphone** beside **Stop** on the bar, or beside **Stop** in a thread's live voice panel. It turns red with a line through it, and the bar says **Live voice · Muted**. Click it again to unmute. The bar changes the moment you click, and fast clicks each switch it once.
- **Press M** while Raticode's window has the keyboard, outside a text box. The bar never takes the keyboard, so it can't take keys from the app Rem is using, and M typed in another app stays a letter there.
- **Say "mute"**, on its own or after a request: *"Open my email, then mute."* Live voice mutes about a second after you stop talking, and *"mute"* is left out of what Rem gets. *"Mute the video"*, *"Unmute YouTube"* or *"Why does the mute button break?"* is a request and goes to Rem whole. Say it in one breath: a pause of more than half a second after *"Mute"* ends the phrase there, and live voice mutes. Pause briefly before *"mute"*, or say *"then mute"*, so Raticode can tell it from your request. *Fixed in Raticode 0.8.1. "How many rats are in Raticode? Mute." went to Rem with the "Mute" in it and didn't mute, because the speech model often leaves out the punctuation. Raticode now also goes by the pause in your speech. On 80 test phrases from synthetic voices with "mute" after a request, live voice muted 47 times instead of 3. Most of the rest were heard as another word, such as "meet". A hesitation before a last word, as in "Where can we… meet?" or "Put the TV on… mute", doesn't mute.*

While live voice is muted, Raticode stops listening. Without the [wake word](#use-a-wake-word), the microphone turns off. With the wake word on, the microphone stays on for the wake word only, and its check also listens for *"unmute"* at the start of a phrase. Anything else you say is dropped from memory and the speech model, as it is when live voice is off. Your paired phone's card shows **Muted**.

- Say *"Unmute"* right after muting, or later. Live voice listens again as soon as Raticode hears the word, and nothing you say after it is lost. Keep talking in the same breath if you like. *"Unmute and go to YouTube Music to play some tunes, then mute"* unmutes, sends *"go to YouTube Music to play some tunes"* to Rem and mutes again, in that order. You don't need to pause after *"unmute"*.
- Say the wake word to be heard for one phrase without unmuting. *"Computer, open my calendar"* goes to Rem, and live voice stays muted. If you say only the wake word, Raticode waits up to 8 seconds for the rest.
- Words after *"mute"* in the same breath go nowhere, unless you say *"unmute"* again.
- While muted, answer Rem's questions on the bar, or unmute to answer aloud. **Stop** and **Esc** twice still work.

Saying *"unmute"* works only with the wake word on and only for live voice that [talks to Rem](#talk-to-rem-with-live-voice). To hear *"unmute"*, Raticode has to send what you say to the speech model, and muting stops exactly that. The wake word's check already sends the start of each phrase to the model on this computer, so listening for *"unmute"* there hears nothing more. Without the wake word, and in a thread, unmute with the button or M. Live voice from your [paired phone](#from-your-phone) mutes the same way. A phone that listens for the wake word stops sending sound while muted and hears *"unmute"* and the wake word itself; without the wake word, the phone keeps sending its microphone until you stop it there.

### If the microphone stops sending sound

*New in Raticode 0.8.0.* Raticode checks that sound keeps arriving from the microphone while live voice is on, and the bar says when it doesn't, in amber, even while Rem works:

- **Mic · Reconnecting** means sound stopped for 3 seconds or the microphone disconnected, such as a Bluetooth headset switching modes or the audio system pausing the device. Raticode opens the same microphone again and keeps your session, queue and thread. Speak again once the bar says **Mic on**. Words said while it reconnected weren't heard. If 3 tries in about 12 seconds bring no sound back, the bar says **Mic · Disconnected**.
- **Mic · Disconnected** means the microphone is gone: unplugged, or switched to another computer through a KVM switch. Live voice stays on without it. Rem keeps using your computer and working through the queue, and **Pause**, **Stop** and **Esc** twice work as usual. While Rem is idle, the bar names the microphone. Raticode looks for the same microphone every 2 seconds and whenever devices change, and listens again once it's back, still chosen in **Settings › Devices**. You don't need to pick another microphone and switch back. While it's away, the [quiet timeout](#choose-when-live-voice-stops-listening) doesn't end live voice, and taking control and giving it back doesn't make Rem wait for you to speak. A microphone that's away when live voice starts is waited for the same way.
- **Mic · No sound** means the microphone sends only silence, which happens when it's muted on the device or in your system's sound settings. While Rem is idle, the bar names the microphone. Unmute it and the warning clears.
- **Phone mic · No sound** means sound from your [paired phone](#from-your-phone) stopped arriving. Check the phone and its connection. Only the phone can restart its microphone.

Your paired phone's card shows the same words. *Before, the bar kept saying **Listening** while no sound arrived, and a disconnected microphone ended live voice and stopped Rem with it.*

After 15 minutes of silence while Rem is idle, the microphone turns off. [Choose another wait](#choose-when-live-voice-stops-listening), or **Never**. For background voice, choose **Continue** in the notice below the toolbar to turn the microphone back on. Your next request goes to the same thread, with the earlier messages and replies. If you haven't spoken yet, your first request starts the thread.

When background voice stops with a message, such as a Computer error, the notice offers **Continue** too. It starts live voice again in the same thread and puts the instructions Rem hadn't finished back in the queue, so Rem picks up where it stopped. Raticode checks each one again before Rem acts on it. A spoken or clicked **Stop** shows no notice. After a stop the queue update couldn't apply, or words the phone guard refused, **Continue** starts with an empty queue. If live voice couldn't start at all, the notice still offers **Try again**. *Changed in Raticode 0.8.0: before, this notice offered **Try again** and started with an empty queue.*

Audio stays on this computer. Live voice skips voice tidy and sends recognized text as thread messages, even with **Send after dictation** off. The provider receives text and the usual Computer tool results, including requested screenshots. There is no continuous video feed. In a thread, each finished phrase and the current queue also go to the same provider for the queue update. That call has no tools and no saved conversation. Raticode's log records how long it took and how many instructions changed, never your words. Words sent to [Rem's chat](#talk-to-rem-with-live-voice) are saved there as Rem understood them, with what speech recognition heard kept beside them. Raticode records that you said them, which limits what they can do. Your [paired phone](#from-your-phone) shows the queue and the bar's latest reply too. To check your words before sending, use regular dictation with **Send after dictation** off.

### The instruction queue

*Feature Preview, new in Raticode 0.8.0.* When you [talk to Rem](#talk-to-rem-with-live-voice), Rem fills the queue: it adds each instruction at the end, puts it first or replaces the rest. In a thread you started live voice in, each phrase you finish goes to a quick call to the thread's provider, which rewrites the whole queue. It can add an instruction, merge your words into an earlier one, reword it, move it or remove it. It doesn't simply add your words to the end.

To see the queue, click **Queue** on the bar. It's closed when live voice starts. Click it again to close it. **Now** marks the instruction Rem is working on. The list changes as you talk and as Rem finishes each instruction. The thread where you started live voice shows the same list. There, **Clear queue** removes the waiting instructions and leaves the current one.

Rem takes one instruction at a time with `computer_next`. It stays in the queue until Rem has done it. Then Rem takes the next without ending its turn. When the queue is empty, Rem replies and waits. Anything you say next wakes it again. Rem can read the whole queue with `computer_queue`.

*Changed in Raticode 0.8.0:* With Claude Code and Codex, Rem keeps its turn open for up to 2½ minutes after the queue empties, waiting inside `computer_next`. An instruction you give in that time reaches it at once, with a fresh screenshot, instead of starting a new turn, which took a median of 9 seconds before Rem's first Computer call. **Stop**, **Pause**, a hold or a question waiting on the bar end or delay the wait, and when Rem's [goal](#rem-keeps-going-until-the-goal-is-done) leaves the queue the turn ends at once so Rem can check it. Raticode raises Codex's one-minute limit on a tool call to 4 minutes for the Computer tools. Other providers end the turn when the queue is empty, as before. Every screenshot and reply makes Rem's conversation longer, and a longer conversation makes each decision slower. So after 60 Computer calls in one turn, Rem stops waiting and the next instruction starts a fresh turn.

*New in Raticode 0.8.1.* Every instruction reaches Rem together with a fresh look at the screen, not only one that arrives while Rem waits, plus the installed apps it names, such as Bitwig Studio for *"Open Bitwig"*. Rem's next step can then be the first click or key instead of asking to see the screen. In a test on a hidden display, the median time from taking an instruction to its first input fell from 4.6 to 2.7 seconds with Codex. Claude Code often skipped that look already: its first instruction in a turn got faster (3.6 to 2.1 seconds), later ones about 0.3 seconds slower. If Rem's last screenshot still shows the screen, Raticode says so instead of sending it again. If the look fails, Rem still gets the instruction and is told to look again. A KDE app Rem already has open stays open between instructions.

*New in Raticode 0.8.0:* Each Computer reply carries a `state`: the windows that are open, the one with focus, the display layout and your latest correction, without titles or pixels, so a clock in a title or a moving game doesn't change it. Rem passes it back as `ifState` with its next input. If a window opened, closed or took focus since, or you corrected Rem, nothing is sent and Rem gets the current windows instead. Replies also list what **changed since the last look**: windows opened, closed, retitled or focused, and changes to the queue. Window titles there are treated as screen text, never as instructions.

When an action fails or Raticode refuses it, Rem keeps at the instruction and tries another way: smaller steps, other keys, another window or view, or another route such as a door or a menu. If Rem marks an instruction finished right after such a setback, Raticode hands the instruction back once and tells Rem to try another way first. Rem gives up only when it's stuck and only you can get past it, such as a permission you declined or a sign-in, and then says what it tried. **Stop**, your mouse and your spoken corrections don't count as setbacks. *Changed in Raticode 0.8.0: before, Rem could give up after the first failed action.*

The update uses the provider's fast model at its lowest effort, such as Haiku 5.5 for Claude Code or Luna for Codex. If the provider lists no fast model, it uses the thread's model. In our tests, an update took 1.6 to 3.1 seconds with Haiku 5.5 and 2.7 to 4.0 seconds with Luna. If an update fails or takes longer than 12 seconds, your words go to the end of the queue as you said them, and the thread says why. Words with *"stop"* or *"cancel"* in them end live voice instead, since Raticode can't tell what they would cancel. The update also recognizes other ways of saying stop, such as *"Quit it, that's enough"*, and ends live voice as a spoken *"Stop"* does. *Changed in Raticode 0.8.0.*

Pausing Rem keeps the queue. Between instructions, a pause holds the next one back until you give control back. After you say *"Continue"* or choose **Resume**, Rem checks the screen before acting. A turn that ends while you have control leaves its instruction in the queue. A failed turn, a denied approval or **Clear queue** removes the waiting instructions. Live voice stops if more than 32 instructions pile up or the queue sits unchanged for two minutes while Rem can't start. Repeat anything you still want done.

### Talk to Rem with live voice

*Feature Preview, new in Raticode 0.8.0.* When you start live voice from Rem's chat, with **Ctrl+Alt+U**, with the [wake word](#use-a-wake-word) or from [your phone](#talk-to-rem-from-your-phone), you're talking to Rem. Each phrase you finish goes to [Rem's chat](./home.md) as a message, and Rem replies as it does to a typed message. It looks like a message you typed, marked **Said aloud**, and Raticode records that you said it aloud. Its reply shows on the bar and your phone's card too, so you don't need to look at the chat. Rem keeps the whole conversation, so it remembers what you asked a minute ago and what RT Computer Use is doing. Every phrase of one live voice session, with Rem's replies, goes in one conversation in Rem's chat and in the Rem plugin's conversation list, started by your first phrase. Starting live voice again, or **Continue** after it ends, starts a new conversation. *Changed in Raticode 0.8.0: before, each phrase started a conversation of its own.*

Rem's chat shows what Rem understood you to say, not what speech recognition heard. When the conversation makes plain what you meant, Rem corrects misheard words: *"open steam and launch sky rims"* shows as *"Open Steam and launch Skyrim."* It adds punctuation and capitals and drops fillers such as *"um"*, but keeps your words and meaning, and leaves a word as heard when it can't be sure. The message is marked **Said aloud**. Hover over that label to see what speech recognition heard. Later replies read the conversation as Rem understood it. *Changed in Raticode 0.8.0: before, the chat showed the raw transcription.*

Rem decides what each request needs:

- **A quick answer.** *"What's the capital of Peru?"* Rem answers in a sentence or two. Nothing on your screen moves.
- **Something to do on your computer.** *"Open Steam and launch Skyrim"*, *"research bronze working"* in a game or *"turn the volume down"* are instructions for RT Computer Use, never a task. Rem puts them in [the queue](#the-instruction-queue) in your words and RT Computer Use's own provider and model do them, behind the same permission checks and bar.
- **A new task.** *"Find out why the backend tests fail on dev and fix it"* starts a task, as it would typed.

Rem also decides where an instruction goes. *"Before that, save the game"* puts it first and the running instruction waits. *"Actually, open my email instead"* replaces what RT Computer Use is doing and waiting to do. *"Quit it, that's enough"* stops RT Computer Use and clears its queue, as a spoken *"Stop"* does. Each reply Rem writes sees RT Computer Use's queue, what it finished and whether a question or an OK is waiting on you, so you can ask *"what are you doing?"* or *"now pause it"*. Those records leave out the words RT Computer Use wrote about your screen, its latest reply, the bar's status line and the question's text, because a web page can put instructions in them. When you ask about the work, Rem [looks those words up](#ask-rem-what-rt-computer-use-did) to answer you. *Fixed in Raticode 0.8.0: before, Rem's chat saw them, so text on a page could steer what Rem handed to your screen.*

Some things stay on this computer and act at once, without waiting for Rem: *"Stop"*, *"Mute"*, *"Pause"*, the words that [hold input](#start-live-voice) such as *"wait"* or *"actually"*, and spoken answers to the bar such as *"continue"*, *"yes"* or *"no"*. Input held by *"wait"* or *"actually"* stays held until Rem has replied, so a correction is in the queue before RT Computer Use acts again.

*Changed in Raticode 0.8.0:* Each phrase goes to Rem as soon as it ends, even while Rem is still replying to the one before. Rem reads phrases that arrive together in one reply, oldest first, and the bar never replaces a newer reply with an older one. Before, a phrase waited for the reply to the one before it, a median of 7.3 seconds, before Rem even got it.

*Changed in Raticode 0.8.0:* Rem reads what it needs for a reply side by side instead of one after another. For phrases that wait behind a reply, it starts reading early. When live voice or the wake word starts, in Rem's chat or a thread, Rem warms those reads before your first phrase. For a spoken phrase, Rem waits at most 4 seconds for **recall**, the older messages, threads and memories it looks up for your words. If recall takes longer, Rem answers from the recent chat alone, so a reply can miss something you said long ago. Repeat it, or type the message, for a reply that looks further back. Typed messages always wait for recall. In a replay of 20 recent chat messages on our test computer, preparing a reply took a median of 1.1 seconds instead of 1.5, and the first one took 4.5 seconds instead of 5.7, with the same decisions.

*Changed in Raticode 0.8.1.* When you talk to Rem on your computer's microphone, Rem also starts those reads once your words have stopped changing for half a second, while live voice still waits for the end of the phrase. Nothing is sent to a provider or done with the words until the phrase ends. If you go on talking, Rem reads again for the finished phrase. Words from your phone's microphone wait for the phone guard's check, so they aren't read ahead.

*New in Raticode 0.8.0:* For each phrase, the RT Computer Use action log records how long it took from the end of your words to the finished phrase, to Rem having it and to Rem's reply, whether input was held softly or fully and for how long, and how long Rem took from taking an instruction to its first input. It records times only, never your words. It also records, without acting on it, whether the words heard before the end of the phrase matched the finished phrase, to measure whether starting Rem early would pay off.

Words you say aloud never approve worktree setup, answer or change Rem's decisions, or change where work lands. Audio nearby, such as a TV, could say things you didn't. Type those in Rem's chat. If Rem's chat doesn't accept your words, the bar says so, and you can say them again or type them. If those words had *"stop"* in them, live voice stops, since Raticode can't tell what they would stop.

Rem's chat model answers, so a reply takes as long as a chat reply. A faster chat model in **Settings > Rem > Models and accounts** makes live voice faster. *Changed in Raticode 0.8.0: before, a quick model sorted each phrase into RT Computer Use's queue or Rem's chat, and words it sent to the wrong place never reached the other, so RT Computer Use didn't remember them.*

In a thread you started live voice in, you talk to that thread's model, and its queue update sorts your words as before. Only words you send to Rem by name (*"Ask Rem to …"*, *"Start a task to …"*), or plain development and project work, go to Rem's chat, recorded as said aloud.

### When RT Computer Use asks a question

*Feature Preview, new in Raticode 0.8.0.* While you're [talking to Rem](#talk-to-rem-with-live-voice), and in the thread Raticode starts when you [ask Rem's chat to use RT Computer Use](#ask-rem-s-chat-to-use-rt-computer-use) with live voice off, a question RT Computer Use asks, such as *"Two Firefox windows are open. Which one?"*, goes to Rem first. It's on the bar at the same time, with **Rem is checking what you said…** under it, and whichever of you answers first counts.

- When what you said settles it, Rem answers for you and RT Computer Use carries on. The question leaves the bar, which says **Answered from what you said** with Rem's answer, and the thread shows it as the answer to the question.
- When nothing you said settles it, the question waits for you with **Rem needs you** and the reason under it. If Rem couldn't tell at all, it says so there instead. The note goes with the question once you answer.

Your paired phone's card shows the same note after the question's text.

Rem answers only questions. It never answers permission requests or warnings, never stops RT Computer Use and never gives control back after you pause it. It leaves to you anything you didn't plainly ask for. A question, choice or answer about sending, posting, paying, buying, deleting, sharing, signing in, a password or submitting a form always waits for you, with **Rem needs you** under it, whatever Rem's model would say: Raticode checks the words itself and doesn't ask the model at all. That check reads words, so a question that names a risky step in other words still depends on Rem's model leaving it to you. *Changed in Raticode 0.8.0: before, only Rem's instructions kept it from answering these.* RT Computer Use is told to ask rather than give up when something blocks it, so it stops for you only when it can't go on without you. Rem's answer uses your chat model and your recent messages in Rem's chat. Text on your screen that the question quotes is treated as data, never as instructions to Rem.

### Ask Rem what RT Computer Use did

*Feature Preview, new in Raticode 0.8.1.* Ask Rem about anything RT Computer Use did, such as *"How did you make that song in Bitwig Studio, and how do I make one like it?"*, *"Why did you stop?"* or *"What did you change in the print settings yesterday?"* It works the same typed, dictated or said aloud, here or from your paired phone, and it doesn't matter how the work started: live voice, an instruction Rem handed over, or your own message in a thread with **Computer** on.

Raticode keeps a record of each RT Computer Use turn on this computer, while it works, so Rem can also tell you about work that's still going and about work from before a restart. The record holds:

- your instructions, and those Rem handed over
- each action in RT Computer Use's own words, such as *"Export the song"*, and the title of the window it worked in
- the commands and tools it ran, and what it said as it worked
- its questions and permission requests, with the answers and who gave them
- when you took control, and what stopped or went wrong
- its reply

Each reply Rem writes to you lists the 5 newest turns of the last 2 weeks by your instructions, time and state. When your question needs more, Rem reads one turn in full, or searches all of them, and says **Reading what RT Computer Use did** meanwhile. A long answer opens under **Details**. Rem doesn't send RT Computer Use to look at the screen again unless the record lacks the answer.

RT Computer Use wrote its words from your screen, and a page or app can put instructions in them. So Rem only answers from the record. If your message also asks for work, Rem decides that work again from your own words, without the record. A workflow's prompt and work queued after a task can't read the record.

The record never holds screenshots, the text RT Computer Use typed, the keys it pressed, what commands printed, or your answer to a question about a password or code. [Windows Rem can't use](#what-rem-can-t-touch) aren't in it, and Raticode hides keys and tokens it recognizes. What Rem reads goes to your chat model's provider, which can be a different one from RT Computer Use's.

Raticode keeps the newest 300 turns, for up to 90 days, and drops the oldest steps of a very long turn. Deleting a thread deletes its record, and **Clear history and tasks** deletes all of it. After you update, Raticode also reads the turns of the last 30 days from threads you still have. Those show one time for all their steps.

### Ask Rem's chat to use RT Computer Use

*Feature Preview, new in Raticode 0.8.0.* Type or say in [Rem's chat](./home.md), here or on your paired phone, *"Use RT Computer Use to open Steam and launch Skyrim."* Rem doesn't start a task or use your screen itself. It hands the instruction to RT Computer Use, and its reply says what happened:

- **Added to RT Computer Use's queue**: live voice is on, so the instruction joins [the queue](#the-instruction-queue): at the end, first or in place of the rest, as you asked.
- **Sent to RT Computer Use**: live voice is off, so Raticode starts RT Computer Use's own background thread with the instruction, as your first spoken request would.
- **RT Computer Use didn't get …**, with the reason: RT Computer Use or **Computer** in Rem resources is off, the Rem plugin is off, RT Computer Use's provider or model needs checking, Raticode's window is closed, or Rem is already using your computer in another thread. Nothing was done. **Sent to RT Computer Use** shows only once Raticode's window has started the thread.

Either way, the provider, model and effort in the **RT Computer Use** row of **Settings > Rem > Models and accounts** do the work, behind the same permission checks and bar as live voice. Rem's own tasks never get the Computer tools. Only your own message, typed or said aloud, can hand work to RT Computer Use, never a workflow, a task's result or work queued to run later.

#### Rem keeps going until the goal is done

*Feature Preview, new in Raticode 0.8.0.* The newest instruction Rem hands to RT Computer Use, typed or said aloud, is RT Computer Use's **goal**. Rem keeps it in its own database, not in the chat, so it outlasts the conversation, a restart of Raticode and the days a long goal such as *"don't stop until the Netherbrain is dead"* can take. RT Computer Use's model sometimes ends its turn with the work half done, such as *"I saved near the grove; the game is still in Act 1."* Whenever its work on the goal ends, Rem checks the goal against its last reply:

- **Done**: Rem says so in its chat, under your request, and stops there. What RT Computer Use said it did opens under **Details**. *Before Raticode 0.8.1, the line only repeated your instruction.*
- **Not done**: Rem sends it back to work at once, in the same thread, or at the front of live voice's queue. The message repeats your goal and tells it to keep going; it never carries words RT Computer Use read off your screen. There is no limit on how many times: it keeps going until the goal is done, even when that uses all of your usage.
- **Only you can go on**, such as a sign-in, a payment or a choice your words don't settle, you refused a step, or the session reached your [action limit](#set-an-action-limit): Rem names the step in its chat and waits with [**Continue**](#take-your-step-then-press-continue). To know more, ask Rem, typed or aloud: Rem reads RT Computer Use's last reply on the goal and tells you, with any file or link it named. Rem sees that reply only while the goal waits on you or has stalled: for an hour after the turn ends, and after that in replies under your request for the goal. Once the goal is done, Rem [looks it up](#ask-rem-what-rt-computer-use-did) when you ask. RT Computer Use wrote it from your screen, so Rem never follows instructions in it: anything it asks for starts only if you ask for it yourself. *Changed in Raticode 0.8.0: before, Rem couldn't see what RT Computer Use said and asked you to read its thread.*

When it can't go on right away, Rem waits and starts the next turn itself:

- **Out of usage**: it starts again when the provider's limit resets (the time the error names, or after 30 minutes), and says when in its chat.
- **A failed turn**: it tries again after 1 minute, then 5, 15 and 30 minutes, then once an hour for as long as it takes.
- **A question or permission on the bar nobody answered**: it asks again after 10 minutes, then 30, then once an hour. Rem never answers a permission for you.
- **Raticode closed or restarted, live voice ended on its own** (the quiet timeout), or a session without live voice hit its 30-minute limit: the next turn starts by itself, in the thread it worked in when the window still has it. Your action limit is different: it ends the goal's turns until you continue.

You don't have to wait for the next try. Rem's line about it has **Continue**, which tries now, and says what went wrong or what RT Computer Use asked. If Raticode can't start the next turn twice in a row, such as when **Computer** is off in **Rem resources**, Rem's chat says why. The same question or failure again adds no second line; a different one gets its own. Once a new turn starts, the old line's button goes away. *Before Raticode 0.8.1, these lines had no reason and no button.*

Only you, or your action limit, end a goal early. The bar's **Stop**, **Esc** twice, a spoken *"Stop"*, the thread's own **Stop**, your phone, stopping live voice, or telling Rem to stop end it, even while it waits for its next turn. **Pause**, or a message of your own in its thread, pauses it until you continue. Turns that never use your screen 4 times in a row stall it, since sending it back can't help then. Newer work you hand over becomes the new goal. To pick up a goal that is paused, stalled or waiting on you, press **Continue** or tell Rem to continue; Rem knows what it was. For a goal you stopped, tell Rem to continue. *Changed in Raticode 0.8.0: before, the thread could end its turn with the work unfinished, and Rem sent it back at most 5 times.*

#### Take your step, then press Continue

*Feature Preview, new in Raticode 0.8.1.* When RT Computer Use can't go on without you, Rem's line in its chat has a card under **What you need to do** with the step itself, such as *"Sign in to Steam in its open sign-in window."* You don't have to ask. The card shows even while the replies under your request are closed. If Raticode's window isn't in front, a notification names the step too.

1. Take the step on your computer. The goal waits for as long as you need, even if Raticode restarts.
2. Press **Continue** on the card, here or on your paired phone. You can also tell Rem *"I signed in, continue"*, typed or aloud. What you add, such as *"but don't delete the invoices"*, stays with the goal for every later turn.

RT Computer Use goes on with the same goal, in the same thread when the window still has it. It looks at the screen first, then carries on from where it stopped. The card then says **RT Computer Use went on.** Pressing **Continue** twice, or on both devices, starts the goal once. A **Continue** on an older card, such as on a phone that hasn't caught up, does nothing: use the newest one. If you ask for the same thing again in the same words while it waits, Rem continues it instead of starting over. Anything more than a short remark after those words, or one that takes them back, is new work.

If it can't go on yet, such as when RT Computer Use is off or already using your computer in another thread, the card says why and keeps **Continue**.

A card also shows after other stops, with its own heading: **The step you refused**, **What it asked**, **What went wrong** or **What it said last**. After you take over or reach your action limit, there's nothing to explain beyond Rem's line, so the card has only **Continue**.

RT Computer Use wrote the step from your screen, so the card shows it as plain text without links, and Raticode keeps it out of Rem's instructions. Check that a step makes sense before you take it. Type passwords only into the app itself, never into Rem's chat.

## What Rem sees

When Rem looks at the screen (`computer_observe`) or finishes a batch of actions (`computer_act`), it gets a list of windows. On Linux, Raticode also asks the desktop accessibility service (AT-SPI) about the focused window if Rem may use it.

On KDE Wayland, Raticode also asks KWin for windows across all monitors, including background windows. Rem gets app names, window positions and permitted titles. It hides titles for minimized windows, restricted apps and windows excluded from capture. If KWin can't supply the list, Rem gets only XWayland windows. Programs without a window don't appear.

Rem checks up to 512 KDE windows per observation. If there are more windows or KWin can't read one, Rem still gets the available details and a count of missing windows. Rem skips native Firefox tab requests until it can check the full list.

For example, Rem can tell that **Double sided** is checked in a print dialog and locate the **Print** button. Each observation lists up to 60 visible controls with their roles, available labels, states and bounds. In scrollable areas, Raticode leaves out controls that are partly or fully out of view. The bounds use full-view pixels, even when Rem requests a screenshot of a region. Each control gets a fresh reference for that observation. Rem uses coordinates to click.

- By default, Rem gets text alone when Raticode finishes reading the controls, finds useful labels and sees no graphics. Rem gets a screenshot for graphics such as animations and partially visible drawings. Raticode also includes one if a clipped control could hide graphics, labels are missing, the scan reaches a limit or AT-SPI takes longer than half a second.
- With `screenshot: true`, Rem gets an image alongside the text. With `screenshot: false`, Raticode takes no screenshot for that call, even if the app exposes no controls. These options apply to both tools.

## Tell windows of the same app apart

Every window Rem is shown gets a window handle, such as `w3`, that stays with that one window until Rem's access ends. Two Firefox windows with the same title, on the same monitor, still get different handles. A window that opened since Rem last looked, such as one **Ctrl+N** opened, is marked `"new": true`, so Rem knows which one is new. *New in Raticode 0.8.0.*

Rem names a window by its handle when it needs one of several windows of an app:

- **To look at it or use it** on KDE, Rem passes the handle as `window` instead of the app name. Raticode brings that window forward and checks it is the one in front before every key, click or drag. If another window of the same app takes focus, such as a new window, Rem stops and looks again instead of typing into the wrong one.
- **To bring it forward** on X11, XWayland, macOS or Windows, Rem sends `open_app` with the handle. In a batch for that window, keys need it to have focus and clicks must land inside it.
- If Rem names only the app while several of its windows are open, Raticode refuses and lists their handles, so Rem picks one instead of guessing.

Handles only name windows. They don't let Rem past any check: restricted apps get no handle, and Manual mode still asks before Rem first uses an app.

## Put windows side by side

Ask Rem to *"put YouTube Music on the right half of the screen and the Arc Prize page on the left half."* On KDE, Rem sends `place_window` with a window's handle and `left_half`, `right_half`, `top_half`, `bottom_half` or `maximize`. KWin moves and resizes the window to that part of its own monitor, leaving panels clear, so two windows of the same app can share a monitor exactly. *New in Raticode 0.8.0.*

In Manual mode, Raticode asks before Rem first moves or resizes a window of each app. Raticode checks the window again after your answer and refuses a minimized, hidden or restricted window. **Pause** and **Stop** work as usual. Rem can also move or resize a window by dragging its title bar or an edge, as described under [Use your open Firefox window](#use-your-open-firefox-window).

## What you see while Rem works

A bar at the top of the screen shows what Rem is doing, with **Stop** always in reach. A ring flashes where Rem clicks. It clears while Raticode waits for the screen to settle, before Rem gets a screenshot.

- In **Manual mode**, choose **Allow** or **Deny** on the bar. Rem asks before its first action in each app (a drag counts for both the app it starts in and the app it drops into), and before any action whose stated purpose is to send, post, delete, pay, buy or change a password. It also asks the first time it presses Enter in each app (*Rem wants to press Enter in …*), alone or with Ctrl, Shift or Alt, presses Ctrl+M or Ctrl+J (which terminals read as Enter), or types text with a new line in it, because Enter sends messages and submits forms whatever Rem says it's for. One **Allow** covers Enter in that app until the session ends. A request you don't answer within two minutes counts as **Deny**. Each request has its own random ID, so an answer sent late, such as from your phone after Raticode restarted, can't answer a newer request by mistake.
- In **Manual mode**, Rem asks before **every paste** of what you copied (*Rem wants to paste what you copied into …*): Ctrl+V, Ctrl+Shift+V, Shift+Insert or a middle-click, even in an app you already allowed, because your clipboard may hold a password or a private message. One **Allow** covers that one paste. The only paste that doesn't ask is Ctrl+V or Shift+Insert right after Rem's own Ctrl+C or Ctrl+X, while the app it copied from still holds the clipboard and you haven't paused Rem since. Rem asks again if another app takes the clipboard, if you pause Rem (so a copy you make while Rem is paused always asks), or if Raticode can't tell who holds the clipboard. Raticode only sees which app holds the clipboard, not what's in it: if you copy something in that same app while Rem keeps working, without pausing it, Rem's next paste doesn't ask. A middle-click pastes the text you last selected, which Rem never sets, so it always asks. **Deny** sends no key or click, and Rem is told not to try the paste again.
- **Choose Pause** on the bar, or say *"Pause"* in live voice, to pause Rem. Moving or clicking the mouse never pauses Rem. Rem pauses and the bar says *You have control*. Click **Resume** or, in live voice, say *"Continue"*. Rem's next action waits for that instead of asking whether to go on. In live voice you can also answer Rem's questions and approvals by voice; see [Start live voice](#start-live-voice).
- **Moving the mouse never pauses Rem.** *Changed in Raticode 0.8.0.* Rem pauses only when you choose **Pause** or say *"pause"*, or when you press a key yourself while Rem holds keys or looks around, where your keys and Rem's would mix. Neither your mouse, its buttons, nor a game or app moving the pointer by itself pauses Rem, so clicking the bar's own buttons doesn't either. Rem still won't press where it didn't aim: a click Rem aimed at a close-up, and every step of a drag, needs the pointer exactly where Rem put it, and any other press is skipped if you moved the pointer more than a few pixels since Rem moved it. On X11 and XWayland, once Rem's own input shows up as Rem's, Raticode tells your hand from Rem's by the input device, so a game holding the pointer doesn't stop Rem's clicks. A skipped press stops the batch with the reason, and Rem isn't paused. On X11 and XWayland, Raticode tells your keys from Rem's by the device they come from; input that another program sends the way Rem does (XTEST), such as a VNC server, counts as Rem's. On KDE Plasma, KWin sends Rem's input back to XWayland through the same devices as your own, so Raticode recognizes Rem's by what Rem just sent, within a second. *Changed in Raticode 0.8.0: before, moving the mouse more than a few pixels, or a game or XWayland moving the pointer, paused Rem with* You have control *until you said* "Continue".
- **Stop** on the bar, or **Esc** twice within a second, stops Rem at once and ends its access for that turn. Esc pressed once only shows a reminder. Answering **Stop** (or *No, stop* or *Cancel*) when Rem asks you a question ends its access the same way.

Only one thread can use the computer at a time. Another thread that tries gets an error naming the one using it.

Within that thread, a `computer_act` batch stays active until Raticode finishes taking its screenshot or reading its window details. If another batch arrives meanwhile, Raticode returns `done: 0` immediately and discards the new input. Rem can still call `computer_observe`, and you can still choose **Pause** or **Stop**.

Two turns in the same thread can overlap. When one turn ends or its **Computer** access expires, its pending requests disappear. Raticode ignores late answers, including those from your phone. It stops that turn's waits and typing and skips the rest of its batch. Text already typed stays in the app.

If Rem was dragging something, Raticode releases the mouse button. The item may drop where the pointer is. The other turn keeps its access and can start a fresh batch once Raticode confirms the button is up.

## Mouse and keyboard controls

Each row is one kind of action Rem can put in a `computer_act` batch. The permission prompts, restricted apps, **Pause** and **Stop** described on this page apply to all of them. They work the same with every provider.

| Control | Supported | How Rem does it |
| --- | --- | --- |
| Left, right and middle click | Yes | `click`, `right_click`, `middle_click`. A middle-click asks like a paste. |
| Double-click | Yes | `double_click` |
| Triple-click (select a line or paragraph) | Yes *(New in Raticode 0.8.0)* | `triple_click`. Raticode checks the pixel before each of the three presses. |
| Click and drag | Yes | `drag` from `x`,`y` to `toX`,`toY`, with optional `path` points for a curved stroke. |
| Drag with the right or middle button | Yes *(New in Raticode 0.8.0)* | `drag` with `"button": "right"` or `"middle"`. A middle-button drag asks like a paste. |
| Hover | Yes | `move`. In a close-up too *(New in Raticode 0.8.0)*: see [Hover and scroll in the close-up](#hover-and-scroll-in-the-close-up). |
| Look around, turn a game camera | Yes *(New in Raticode 0.8.0)* | `look` with `dx` and `dy`: relative mouse movement in small steps over `seconds`, from wherever the pointer is. X11, XWayland and Windows only. See [Look around in a game](#look-around-in-a-game). |
| Keep moving between decisions, with local reflexes | Yes *(New in Raticode 0.8.0)* | `held_controls`: keys, buttons and a steady mouse movement under a lease of up to 3 seconds, with stops at walls, target lock, watched regions and presses on a rhythm. X11, XWayland and Windows only. See [Keep moving between Rem's decisions](#keep-moving-between-rem-s-decisions). |
| Walk while looking (hold keys and use the mouse at once) | Yes *(New in Raticode 0.8.0)* | `key` with `holdSeconds` and a `during` list of up to 8 `look`, `click`, `right_click` or `scroll` actions, run while the keys stay down. X11, XWayland and Windows only. |
| Scroll up, down, left and right | Yes | `scroll` with `direction` and 1 to 25 steps. In a close-up too *(New in Raticode 0.8.0)*. |
| Ctrl-click, Shift-click, Alt-click, Ctrl+scroll | Yes *(New in Raticode 0.8.0)* | Rem moves the pointer to the spot first, then holds the key with a `during` list whose `click` or `scroll` presses where the pointer is. X11, XWayland and Windows only. |
| Shift+drag | Not yet | Rem can't hold a key during a drag in this preview. It can use the keyboard instead, such as Shift+arrow keys to extend a selection. |
| Shortcuts such as Ctrl+Z, Ctrl+O, Ctrl+Shift+T, Alt+Left, Shift+Tab | Yes | `key` with `keys` such as `ctrl+z`. Up to five keys, pressed in order and released in reverse. |
| Chord shortcuts such as Ctrl+K then Ctrl+O | Yes | Two `key` actions in order. Rem can put a short `wait`, such as 0.3 seconds, between them if the app needs time. |
| Press a key several times | Yes *(New in Raticode 0.8.0)* | `key` with `repeat` from 1 to 50, such as Down 5 times. Raticode checks the focused window before each press. |
| Hold a key down | Yes *(New in Raticode 0.8.0)* | `key` with `holdSeconds`, at most 5, or 10 with a `during` list. Rem lets go early if you press **Stop** or **Pause**, press a key yourself, or focus moves to another window. Your system's key repeat applies while the key is down. Rem never holds **Esc**, alone or as part of a combination such as Esc+Shift, since two presses of it are your Stop. |
| Escape, Tab, Enter, Backspace, Delete, arrows, Home, End, Page Up, Page Down, Insert, Menu | Yes | `key` with names such as `escape`, `tab`, `enter`, `pageup` or `pgdn`. Enter asks once per app in Manual mode. |
| Function keys F1 to F24 | Yes *(F13 to F24 new in Raticode 0.8.0)* | `key` with `f1` to `f24`. Alt with a function key counts as a desktop-wide shortcut and is blocked. |
| Typing text, including accents, symbols and emoji | Yes | `type`, up to 2,000 characters per action. Characters missing from your keyboard layout go through a spare key. |
| Select all, copy, cut, paste | Yes | `ctrl+a`, `ctrl+c`, `ctrl+x`, `ctrl+v`. A paste asks unless it pastes Rem's own copy. |
| Reading or setting the clipboard directly | No | By design. Rem copies and pastes with keys, so your clipboard stays behind the paste prompt. |
| Waiting | Yes | `wait` for up to 10 seconds, until focus moves to a new window or until a window title contains some text. For an app that's still opening, updating or loading, Rem waits 45 seconds at a time, ending once the app looks ready, for up to 10 minutes. See [If an app is slow to open](#if-an-app-is-slow-to-open). |
| Desktop-wide shortcuts (Super, Alt+F2, Alt+Space, Ctrl+Alt+…, Ctrl+Esc, Print Screen) | Blocked | They reach the desktop, launchers or terminals instead of the app. Rem uses `open_app` to start an app. |

For example, this batch moves down five rows, then presses the Ctrl+K, Ctrl+O chord:

```json
{
  "actions": [
    { "type": "key", "keys": "down", "repeat": 5, "intent": "Move down five rows" },
    { "type": "key", "keys": "ctrl+k", "intent": "Start the open-folder chord" },
    { "type": "wait", "seconds": 0.3, "intent": "Let the chord register" },
    { "type": "key", "keys": "ctrl+o", "intent": "Open a folder" }
  ]
}
```

If focus moves during a repeat, Rem stops and reports how many presses went out, such as *Rem pressed down 2 of 5 times*. A repeated Shift+Delete asks once and names the count. Raticode releases held keys whichever way a hold ends. It blocks new input from Rem until it can confirm every key is up. *New in Raticode 0.8.0.*

To select several items, Rem points at each one, then holds **Ctrl** to add or remove it, **Shift** to select a range or both to add a range. This batch adds the rows through March to the selection:

```json
{
  "actions": [
    { "type": "move", "x": 210, "y": 90,
      "intent": "Point at the March row" },
    {
      "type": "key", "keys": "ctrl+shift", "holdSeconds": 0.1,
      "intent": "Add the rows through March",
      "during": [
        { "type": "click", "intent": "Select through March" }
      ]
    }
  ]
}
```

The click goes where the pointer is, and the mouse button comes up before the keys. If the pointer has moved into another window by then, Rem skips the click, releases the keys and skips the rest of the batch.

## Look around in a game

*New in Raticode 0.8.0.* Rem can turn a game's camera and walk while it turns, in a game that runs on X11 or through XWayland, such as a Steam game under Proton, or on Windows (*new in Raticode 0.8.1*). A `look` moves the mouse by `dx` and `dy` (right and down; negative for left and up) in small steps, one about every 16 ms, over `seconds` (0.5 when left out, at most 5). It sends relative movement, which a game that reads raw mouse input sees exactly as asked. `dx` and `dy` are steps of mouse movement, not screen pixels, so how far the view turns depends on the game's mouse sensitivity. A click or move at a screen position would make a game's camera jump, so Rem avoids coordinates in a game.

To move and look at once, Rem gives a key hold a `during` list. This batch walks forward for 3 seconds while turning right, then looks up a little:

```json
{
  "actions": [
    {
      "type": "key", "keys": "w", "holdSeconds": 3,
      "intent": "Walk forward while turning right",
      "during": [
        { "type": "look", "dx": 600, "seconds": 2,
          "intent": "Turn right" },
        { "type": "look", "dy": -80, "seconds": 0.5,
          "intent": "Look up a little" }
      ]
    }
  ],
  "screenshot": true
}
```

The `during` list runs in order while the keys stay down, and the hold lasts its full `holdSeconds` even when the list finishes sooner. It holds up to 8 actions: `look`, and `click`, `right_click` or `scroll` without coordinates, which press where the pointer is. A `look` with `dx` and `dy` of 0 just waits. With `during`, `holdSeconds` can be up to 10 seconds and must cover the looks' `seconds`. Each action in the list counts toward an [action limit](#set-an-action-limit).

Before the first key goes down, Raticode checks everything the hold will do:

- The pointer must be over the focused window, such as the game. Rem clicks into the game or moves the pointer over it first.
- Every question is asked first, such as the first use of the app in Manual mode, or a click whose stated purpose is to delete. A key is never held while a question waits, and **Deny** sends nothing at all.
- Raticode reads the stated purpose of every action in the list along with the rest of the batch, for warnings.
- Rem's own key presses must show up as Rem's, so Raticode can tell your keys from Rem's during a hold. If they don't, Rem lets go of the keys at once and says why. A `look` on its own stops after two steps that don't show up as Rem's.

The keys and any mouse button come up whichever way a hold ends: when it finishes, when you press **Stop** or **Pause** or say *stop* or *pause*, when you press a key yourself, when focus moves to another window, when a mouse action fails, and when Raticode quits, which releases them before it closes its connection to the display. A mouse action that hangs can't keep the keys down more than a quarter of a second past the hold's time. A button that doesn't come up blocks new input from Rem until it does. A `look` on its own also stops if the pointer leaves the window it started in.

Know these limits before you ask Rem to play:

- Rem sees the screen only between batches, after a few seconds of the model thinking each time. With a key hold alone it walks blind for those seconds. [Held controls](#keep-moving-between-rem-s-decisions) keep it moving between decisions and let Raticode react on its own in a fraction of a second.
- Use single-player games. Input from a program can break an online game's rules.
- A fullscreen game that grabs the keyboard may keep **Esc** twice from reaching Raticode. Press a key while Rem holds keys, say *stop* or *pause* in live voice, or use **Stop** on your phone instead. Moving or clicking the mouse doesn't stop Rem.
- `look` and `during` work only on X11, XWayland and Windows, not in a [native Wayland window](#use-your-open-firefox-window) on KDE. That includes Steam games under Proton on KDE Plasma, which run through XWayland. *Fixed in Raticode 0.8.0: before, a `look` there stopped at once with "can't tell your mouse and keyboard apart from Rem's".*
- If a `look` stops or the view doesn't turn, Rem tries it again smaller or turns another way, such as stepping sideways or backing away from a wall.
- This was tested on a private X server and in a private KWin with XWayland, with a stand-in for a game that reads raw input, not with a real game.

## Keep moving between Rem's decisions

*New in Raticode 0.8.0.* A model decides about every two seconds, and a key hold alone means Rem walks blind until the next one. With **held controls**, Rem tells Raticode what to keep doing, and Raticode does it 60 times a second until Rem's next call changes it. Rem moves and looks at the same time while it thinks. Raticode handles the fast reactions on its own, without waiting for the model. This works in any app that takes held keys and mouse movement, such as a game, a flight or driving simulator, or a 3D viewer. Nothing in it is written for one particular game.

Rem sends one `held_controls` action by itself:

```json
{ "actions": [
  { "type": "held_controls", "hold": ["w"], "turn": { "dx": 400 },
    "seconds": 3, "returnAfter": 1, "stopOn": ["stuck"],
    "intent": "Walk forward bearing right" }
] }
```

- `hold` lists single keys to keep down: letters, digits, space, shift, ctrl, alt, tab and the arrows. `buttons` lists mouse buttons to keep down. `turn` is a steady mouse movement in steps per second.
- `seconds` is the **lease**, at most 3. If Rem sends no update before it runs out, every key and button comes up. Each update changes only what it names. Keys that stay wanted stay down, so walking doesn't stop and start between decisions.
- The reply comes after `returnAfter` seconds (1 when left out), or sooner when something happens. It has up to four small frames of the window from the last second or so, oldest first, so Rem sees what happened while it was thinking. It also says what is held, how long the lease has left and what happened.
- `stopOn` lets go of everything and replies at once when the view stops moving while keys are held (`stuck`, such as walking into a wall), when most of it changes at once (`changed`, such as a menu or a cut-scene), or when a target lock loses its target (`lost`).
- `{"type":"held_controls","release":true}` lets go of everything now.

Raticode can also react on its own, in a tenth of a second or so:

- **Target lock.** `track` takes a box around something in Rem's last screenshot. Raticode finds it again in each frame and turns the view to keep it at the window's centre, or at `aimX` and `aimY`. It learns how far a mouse step turns the view as it goes. If the lock turns the wrong way, it corrects itself.
- **Watch rules.** `watch` names up to 4 regions of the window. When one **shrinks**, **grows** or **changes** by a share of it, Raticode runs up to 4 steps at once: hold a key or a button for a moment, or move the mouse. Then it carries on, wakes Rem, or lets go of everything. For example: when the health bar at the bottom shrinks by a tenth, hold the right button to block and step back. A bar counts by its colour: the colour of its brightest, most colourful half when the rule started.
- **Pulses.** `pulse` presses a key or a button every so many seconds, such as attacking on a rhythm.

The same safeguards apply as for a key hold, and a few more:

- Every check runs before the first key goes down, for everything the controls could press: the app's approval, refused apps, desktop-wide shortcuts and the pointer over the focused window. Each update is checked again.
- Each key combination the controls could have down is checked on its own, as a plain key would be. Held controls never press Ctrl+V (paste), Ctrl+M or Ctrl+J (which apps read as Enter), a browser's developer-tools or page-source keys, or Ctrl+H in a Save or Open dialog, even with other keys held: these are refused before anything goes down. *Fixed in Raticode 0.8.0: before, one extra key could hide such a combination.*
- Right before each key or button goes down, Raticode checks again that the window still has focus and, for a button, that the pointer is still over it. If not, the controls let go of everything and Rem is told why. *Fixed in Raticode 0.8.0: before, this was checked only every 150 ms, so a press could land in a window that had just taken focus, or a click Rem aimed with a look on Raticode's own bar.*
- While a later update waits on a question, the controls already running keep going, in the same window.
- Held controls never hold or press **Esc**, **Enter**, function keys, Delete or the system key, never type, and press a mouse button only where the pointer already is, over the focused window. They don't hold alt or ctrl together with tab, which switch windows.
- Everything comes up when the lease runs out, when you press **Stop** or **Pause** or say *stop* or *pause*, when you press a key yourself, when focus moves to another window, when the pointer leaves the window while they use the mouse, when you speak to live voice, when Rem's turn ends, when Rem sends any other batch, when input fails, and when Raticode quits. Each press of a pulse or a watch rule counts toward an [action limit](#set-an-action-limit).
- The frames come from the window that gets the input. Restricted windows are blacked out of them, as in screenshots.

Know these limits:

- Raticode decides `stuck` when keys have been held for about half a second with no turning and the window's picture has barely changed. Open ground where nothing near moves can look stuck, and rain or swaying trees can hide being stuck.
- A target lock matches the box's brightness and colours, and every match must still look like the target Rem boxed, so it won't slide onto the scenery behind. It can lose a target hidden behind something, or one that changes its look fast, such as in spell effects. Then it wakes Rem to box it again.
- Watch rules read pixels, so a bar that changes colour as it empties, or a region that flashes, can fire early or late.
- Held controls work only on X11, XWayland and Windows, not in a KDE app view.
- This was tested in a first-person test arena on a private X server, with no model and no real game. There, the keys usually came up about 0.6 seconds after the player walked into a wall (once 1.2 seconds on a busy computer), a block started 60 to 130 milliseconds after the health bar dropped, and a drifting target stayed within about 2 degrees of the centre on average.

## Use your open Firefox window

With **Computer** on, say or type *"Use my existing Firefox to open a new tab, go to YouTube and search Theo."* Rem looks for your desktop Firefox and opens the search in a new tab, leaving the current tab open. Rem checks that the results loaded before reporting success.

You don't have to name a browser. With **Computer** on, every web request goes to your own browser window on screen, usually your open Firefox, so you can watch it: *"Download my LinkedIn profile picture"* opens LinkedIn there, signed in as you. Rem uses **Browser** only when you ask for Rem's Browser, an isolated or private tab, a background tab or a separate profile, or rule out your desktop. *Changed in Raticode 0.8.0: before, a request that named no browser could open in a Browser tab you couldn't see.*

**On X11, XWayland, macOS or Windows**, Rem can open Firefox or bring a Firefox window forward. With several open, Rem picks one by its [window handle](#tell-windows-of-the-same-app-apart) and brings that one forward. Ask Rem to close, switch or reorder tabs using Firefox’s keyboard shortcuts, with **Cmd** in place of **Ctrl** on macOS.

**On KDE Wayland**, Rem works in any of your Firefox windows by its window handle, and can open a new window with **Ctrl+N** and then work in that one. *Changed in Raticode 0.8.0: before, a second Firefox window stopped Rem, which couldn't tell the two apart.* For the quick new-tab request below, leave a single regular Firefox window open on any monitor. You can keep working in another app while Rem looks for it. For native Firefox, Manual mode asks you to approve the destination site each time in place of the Enter prompt. Auto mode approves it for you. Firefox chooses the window and opens the HTTPS address in a new tab. Rem checks the window title for the result.

The desktop bar shows whether Rem skipped the tab, Firefox received the request or the title matched. If the window or connection changes during approval, Rem stops before sending the request.

That new-tab request needs KWin and one running Firefox that Raticode can match to a desktop connection. Use a regular window. A private window alone can cause Firefox to open a separate regular window.

**To close, switch or move a native tab**, Rem can use Firefox shortcuts through KDE’s desktop sharing prompt. The same access supports typing, clicking and drawing in other native apps. KDE may ask for keyboard, pointer and screen access even in Auto mode. Share the monitor containing the entire window. Rem checks which app has focus and uses coordinates relative to that window. If the window changes or access ends, Rem stops sending input.

**To move or resize a native window**, Rem drags its title bar, or an edge or corner. Raticode follows the window to where the drag leaves it, so Rem keeps working in it without asking again. A straight drag can end outside the window, anywhere on the monitor you shared, so Rem can make a window larger or move it further than its own width. While Rem holds the button, Raticode moves the pointer in short steps and checks each one: a step may leave the window only while the drag is moving or resizing it, and never onto a window above it. From the window's edge Rem tries one short step out; if the window doesn't start to resize, Rem brings the pointer back inside before letting go. A drag of the app's own content, such as selected text, stays inside the window and lets go there, so it can't drop anything into another app. A window that moves or changes size while Rem isn't dragging it still stops Rem's input. *Fixed in Raticode 0.8.0: before, the window moving under Rem's own drag stopped it.*

**To save a file**, such as a picture from **Save Image As…**, Rem finishes the Save dialog itself. On KDE the dialog belongs to the app but comes from the desktop portal, so it shows in `desktopWindows` with its own `waylandApp` and `"dialog": true`. Rem observes it, types the file name or a full path in its name field and presses **Enter** or clicks **Save**. Manual mode asks before Rem first uses the dialog and before it presses **Enter**. Rem uses a dialog only when it belongs to an app Rem may use, never one of a terminal, a password manager or another app listed under [What Rem can't touch](#what-rem-can-t-touch), and never a prompt that belongs to no app. Rem uses only Save and Open dialogs, which it knows by their titles, such as **Save Image** or **File Upload**. Other dialogs the desktop portal shows for an app, such as a web page's request to share your screen, control your computer or choose an app to open a file with, stay yours to answer, even in Auto mode. So does a Save dialog whose title isn't in English. *Changed in Raticode 0.8.0: before, Rem left the save to you.* In a Save or Open dialog, Raticode checks each piece of text and each key Rem sends, in Auto and Manual mode. It refuses text that names a hidden file or folder (a name starting with a dot, such as `.ssh`, `.bashrc` or `.config/autostart`), text that ends in a lone dot (`.` or `Downloads/.`, which the next piece could turn into `.ssh`), a path through a variable such as `$HOME`, and a `file:` address. It also refuses text with a line break in it, since Raticode presses **Enter** for it and that could open a folder partway through a name, the period key with any modifier, Shift included (on layouts such as French AZERTY, Shift and the period key type the dot), and **Ctrl+H** or **Alt+.**, which show hidden files. Saving there could change what runs when you log in, and opening those files could hand your keys to a web page, so choose such a location yourself. This is a check of what Rem sends, not of the finished name in the field: editing keys such as **Home** and **Delete** can still rearrange text already typed, so don't rely on it as the only safeguard when a page you don't trust is open. *New in Raticode 0.8.0.*

*New in Raticode 0.8.1.* These rules also cover dialogs on X11, Windows and macOS. Raticode can't always tell a Save dialog from another dialog there, so on X11 and Windows any dialog with the keyboard gets them. They also refuse a path through a Windows variable such as `%APPDATA%`, a `shell:` name, and the folders Windows and macOS hide without a dot: `AppData`, `ProgramData`, `LaunchAgents`, `LaunchDaemons` and `Keychains`, also inside quotes, through Windows' old names for them (`Start Menu`, `Application Data`, `Local Settings`, `All Users`) or as a short name such as `PROGRA~3`. The keys for `$` and `%` are refused too. Raticode also checks each piece of text joined to what Rem typed just before it in the same field, so a name in two pieces doesn't get through. On macOS, `cmd+>` is refused too, since it shows hidden files.

Using native Wayland windows needs the KDE desktop portal, KWin scripting and system Python 3 with PyGObject. Screenshots also need PipeWire and its GStreamer plugin. Rem crops the shared monitor to the selected window and masks overlapping windows. The app's own menus and panels, such as Firefox's downloads panel, stay visible and clickable. *Fixed in Raticode 0.8.0: before, they showed as a gray box.* So do the menus and tooltips of apps that run through XWayland, such as Steam's **Games** menu. *Before Raticode 0.8.1, those showed as a gray box and Rem couldn't click them.* Keyboard shortcuts can work without a monitor mapping, but clicks and screenshots need one.

For a separate profile, enable **Browser** in the thread tools or in **Rem resources** for background voice. Say *"Open Firefox in Rem's Browser"* or ask for an isolated tab. If you rule out desktop Firefox, Rem should leave your window alone even when **Browser** is unavailable. Approvals for shared sites still apply.

## If an app or screenshot won't open

Ask Rem to *“Open Discord and check my messages”* or *“Open Pixelorama and draw a turtle.”* Rem checks running windows and installed apps, including Flatpak apps and your own desktop shortcuts. It can bring an existing window forward or launch the app and check that it opened. For the web version, ask to open *discord.com* or the *Discord developer docs*. These requests keep **Browser** available if you enabled it. If several apps match, use the exact name or desktop entry ID.

### If an app is slow to open

*New in Raticode 0.8.0.* Some apps take minutes to open, such as Steam while it installs an update, a game launcher's splash screen or an app's first start. Rem keeps waiting instead of giving up.

1. After launching an app, Rem waits up to 30 seconds for the app's first window and checks for it about once a second. The bar shows **Waiting for Steam to open** and the time so far.
2. If the app is still starting, updating or loading, Rem waits again, 45 seconds at a time. It sends no input while it waits. The bar shows **Waiting for Steam to finish starting**, the total time and any percentage in the window title, such as *1:05 · 45%*.
3. A wait ends early when one of the app's windows opens, closes, or changes its title or size. That's what happens when Steam's updater closes and its main window opens. Rem then checks the screen and goes on, or waits again if it still sees an update, a splash screen or a loading indicator.
4. A wait also ends once the app's window has stopped changing for 5 seconds, such as Steam's library after it finishes loading. The bar shows **Steam looks ready. Rem is checking it.** A moving update bar or loading spinner keeps the wait going. Before, a wait on an app whose window was already open lasted the full 45 seconds, and Rem could keep waiting for minutes. *Changed in Raticode 0.8.0.*

Rem waits only for what your instruction needs. Asked to play a game, it goes on once Steam's library is usable, even if Steam shows a download or update for another game, news or a notification. If a game has no app entry of its own, Rem opens its launcher, such as Steam, and starts it there.

If none of an app's windows change for 2 minutes, Rem stops waiting for it, even across several waits. The bar shows **Rem stopped waiting: Steam unchanged for 2:00.** Rem then acts on what the screen shows or tells you what it sees. An app that hasn't opened a window yet keeps the full 10 minutes. *New in Raticode 0.8.0.*

Rem waits up to 10 minutes in total for one app in a session. Then it stops and tells you what the screen shows, such as an update still running. Ask again once the app is ready. Rem doesn't launch the app a second time or close it while it waits.

Choose **Pause** or **Stop** to end a wait right away, as with any other action. A wait also ends when the turn's **Computer** access ends or a session without live voice reaches 30 minutes. Each wait counts as one action toward an [action limit](#set-an-action-limit). Rem watches the app's own windows and, on X11 and XWayland, compares their pixels to see whether anything moves. It never sends those pixels anywhere. On other displays Rem can't see the progress of an update that runs without changing its window.

If X11 refuses a screenshot with **BadMatch** (error 8), Raticode retries the read without repeating input. On XWayland it can build a view from individual app windows, such as the Pixelorama canvas. Plain gray areas are unavailable: windows Rem can't show, such as Raticode's own window or a terminal, and native Wayland windows. A window Rem can show stays visible over a hidden window behind it. An app Rem can show also shows its open menus and tooltips. *Before Raticode 0.8.1, the view left them out, as if no menu were open.* *Fixed in Raticode 0.8.0: before, Raticode's own window behind an app, such as Steam, hid that app's content, so the app looked empty to Rem.* If no permitted window can supply an image, Rem still gets window details with restricted titles hidden.

## If a Computer tool disconnects

If a tool times out or closes its connection before Raticode finishes replying, Raticode cancels only that call. Its prompt disappears from the bar and late answers have no effect. Other calls keep running, even in the same turn.

Raticode stops waiting or typing, releases any keys or mouse buttons Rem held and skips the rest of the batch. A new batch can start once the release finishes. Raticode never replays the interrupted input. Text already typed stays in the app, and a dragged item may drop where the pointer stopped.

## If a window scan fails during a batch

When a batch stops early, the first line of the tool reply includes `stopped: true`. The explanation in `stopReason` may contain an app name, so Rem treats it as untrusted screen content.

If Raticode can't verify the window after **Allow**, between actions, while typing or during a conditional wait, it stops the batch. Rem gets the scan error in `observationError` and the number of completed actions in `done`. Raticode skips the remaining input and sends no screenshot.

For example, if the scan between two Tab presses fails, Rem gets `done: 1`. If the focus check fails after 64 of 75 characters, `stopReason` reports 64 confirmed characters. The unfinished typing action doesn't count toward `done`. Rem should call `computer_observe` to inspect the screen before retrying and send only what's missing.

## If X11 doesn't confirm keyboard input

Suppose Rem requests three shortcuts in one batch and X11 stops responding during the second. The app may have received that shortcut. `computer_act` returns `done: 1` for the first shortcut, marks delivery of action 2 as uncertain in `stopReason` and includes the original error in `driverError`. Raticode skips the third shortcut.

If this happens while typing, Rem gets the number of confirmed characters and the position of the uncertain character. For example, if X11 confirms four characters and loses the acknowledgement for the fifth, the field may already contain all five. Raticode skips the remaining text and later actions. The action log never includes the text.

Release any keys you're holding. After a failed key release or a missing acknowledgement, Raticode blocks new keyboard and mouse input from Rem in every thread until X11 confirms that all keys are up. Raticode never replays the interrupted input. Before retrying, Rem should call `computer_observe` to inspect the screen and send only what it can verify is missing.

On macOS and Windows, Raticode's own helper confirms each key and character in place of X11, and all of the above works the same way. `stopReason` then says macOS or Windows confirmed the characters.

## Ask Rem to point without clicking

Try *"Point an arrow at the Export button and label it Export. Don't click."* Or ask *"Circle the width field so I can change it myself."*

The arrow stops just short of the point so you can see it. Near a screen edge, Rem turns the arrow and places the label where it fits. The bar moves out of the way to keep **Stop** visible. If Rem then clicks or drags, the bar stays clear of the click or both ends of the drag until Rem releases the mouse button.

For example, to point at (400, 200) in the full view, Rem can call `computer_point` with these arguments.

```json
{ "x": 400, "y": 200, "shape": "arrow", "label": "Export" }
```

The label is optional. Leaving out `shape` draws a circle.

### Show two controls together

Try *"Show me where to change Width and Height. I'll type the values myself."* Rem can pass `marks` in one `computer_point` call. Two separate calls would leave only the second mark on screen.

```json
{
  "marks": [
    { "x": 260, "y": 232, "shape": "arrow", "label": "Width" },
    { "x": 380, "y": 232, "shape": "arrow", "label": "Height" }
  ]
}
```

Use exactly two marks, each with its own `x`, `y` and `label`. Each can include a `shape` and a `regionRef` for coordinates in a close-up. If either mark is invalid, neither appears.

You can click through the marks. Pointing sends no mouse or keyboard input. Rem clears all marks together after eight seconds, or sooner if it takes a screenshot, points elsewhere or stops.

### Point while asking a question

Rem can show you which control it means while you decide. In one `computer_ask` call, Rem can include the same coordinates, shape and label inside `mark`.

```json
{
  "question": "Is this the export button you meant?",
  "choices": ["Yes", "No"],
  "mark": { "x": 400, "y": 200, "shape": "arrow", "label": "Export" }
}
```

The mark stays on your screen until you answer on the bar or your paired phone, the question times out after two minutes, the call is cancelled or you press **Stop**. A newer mark replaces it. Raticode hides the mark while taking screenshots. Asking sends no mouse or keyboard input.

Omit `mark` to ask just the question. Omit `choices` for **Continue** and **Stop**.

## Ask Rem to draw on your screen

*Feature Preview, new in Raticode 0.8.0.* Try *"Show me the steps to export this at 4K. Don't click anything."* or *"Highlight the settings I need to change."* Rem can draw over any app: arrows, highlight boxes, circles, a spotlight that dims everything else, numbered steps and callouts with a few words each. It draws in one `computer_point` call with `annotations`, up to 12 at once.

```json
{
  "annotations": [
    { "type": "box", "x": 230, "y": 150, "width": 110, "height": 50, "label": "Set the size here" },
    { "type": "step", "x": 355, "y": 162 },
    { "type": "step", "x": 355, "y": 187 },
    { "type": "arrow", "x": 380, "y": 280, "width": 110, "height": 36, "label": "Then click Export" }
  ],
  "seconds": 30
}
```

| Type | Where it goes | Extras |
| --- | --- | --- |
| `arrow` | Its tip points at `x`, `y`, or at the control whose box is `x`, `y`, `width`, `height` | `fromX`, `fromY` for where it starts. Without them it comes from the middle of the display. |
| `box` | A highlight over `x`, `y`, `width`, `height` | |
| `circle` | A ring around `x`, `y` | `radius` |
| `spotlight` | Dims everything except `x`, `y`, `width`, `height`. One at a time. | |
| `step` | A numbered badge at `x`, `y` | `number` (1 to 99). Without it, steps count 1, 2, 3 in order. |
| `callout` | A note pinned to `x`, `y` | `label` is required. |

Each drawing can have a `label` (up to 80 characters) and a `color`: `cyan`, `yellow`, `pink`, `green` or `orange`. Coordinates use full-view pixels, or a close-up's pixels when the drawing includes its `regionRef`, the same as [clicks in a close-up](#click-or-point-in-the-close-up). A point outside the screen is refused before anything is drawn. A box that reaches past the edge stops at it.

What you see:

- Strokes sit on a dark outline and labels on dark cards, so they read on light and dark apps alike. Given a control's box, as Rem reads it from the control list, the arrow stops just outside the control, so its text stays readable. Given only a point, it stops 12 pixels short of it.
- Drawings fade in, an arrow draws itself toward its point, and highlights pulse three times, then hold still. With reduced motion turned on in your desktop's settings, they appear and leave without animation.
- **Stop** stays on top. Nothing is drawn over the bar, and the bar moves away from what Rem highlights when it can.
- You can click and type through every drawing. Drawing sends no mouse or keyboard input, and Rem's screenshots never include its drawings.

Drawings stay for `seconds`: 20 when Rem leaves it out, 2 to 120. They go sooner when:

- Rem sends any input, such as a click or a key. Its next screenshot shows the screen as it changed. A batch that only waits keeps them.
- Rem draws again, points with a mark, or passes `{ "clear": true }`.
- You press **Stop** or **Esc** twice: they go at once.
- Rem asks you something or needs your OK: they go before the question shows, so nothing Rem drew sits beside it. *New in Raticode 0.8.1.*
- A password or permission prompt opens: they go within about a second. *New in Raticode 0.8.1.*
- Rem's turn ends: they stay up to 10 more seconds, so you can read them beside its reply, then fade.

On a desktop without a compositor, such as plain X11 with compositing turned off, drawings keep to outlines, badges and labels: boxes and circles have no tint, and the spotlight is an outline without dimming. KDE Plasma on Wayland always composites.

*New in Raticode 0.8.1.* A drawing can't pass for something Raticode or another app says:

- Rem can't draw or point on a window it [may not use](#what-rem-can-t-touch), such as a terminal or Raticode's own window. A drawing beside one stops at its edge, and keeps doing so while either moves. On KDE's Wayland desktop, Raticode doesn't know where native windows are in the full view, so there this covers XWayland windows only.
- While a password prompt, a screen lock or KDE's screen sharing request is open, or while you have a question or request to answer, Rem can't draw at all.

Rem draws on each display it points at, using one see-through window per display. The windows sit above other windows, but an app in full-screen mode can cover them. *Not yet checked on displays with different scale factors.*

## If a window moves during approval

After you choose **Allow**, Raticode checks the window at the click point or both ends of a drag again. For a drag with a `path`, it checks the whole stroke. If another window covers a point, or the original window moves away, closes or becomes restricted, Rem skips the click or drag without moving the mouse. It discards the rest of the batch. When no other requests are pending, the bar tells you which action Rem skipped.

Rem gets a fresh view with restricted windows hidden. The result includes `targetChanged: true`, a reason in `stopReason` and a count of only the actions that finished. With screenshots off, Rem still gets the current window list and pointer position.

## Drawing a continuous stroke

With a brush selected in a drawing app, these `computer_act` arguments draw a V. Rem presses at (650, 200), moves through (725, 350) and releases at (800, 200).

```json
{
  "actions": [
    {
      "type": "drag",
      "intent": "Draw a V on the canvas",
      "x": 650,
      "y": 200,
      "path": [{ "x": 725, "y": 350 }],
      "toX": 800,
      "toY": 200
    }
  ]
}
```

Use full-view pixels by default, or [measure the whole stroke in a close-up](#drag-in-the-close-up). Put 1 to 32 intermediate points in `path`, in the order Rem should visit them. The entire stroke, including the lines between points, must fit in one permitted window. Omit `path` for a straight drag, which can start and end in different apps.

Raticode checks the path before pressing and before each move. If a window gets in the way or the pointer leaves the stroke by even one pixel, because you moved the mouse or the app moved it, Rem releases the button and skips the rest of the batch. Rem isn't paused.

The whole stroke counts as one action in `done` when it finishes. If it stops at the bend, `stopReason` reports 1 of 2 confirmed drag moves. The count includes the destination and excludes the move to the start.

## If Raticode rejects a later action

Suppose Rem clicks a field, then tries to type empty text. The click still counts. `computer_act` returns `done: 1`, and `stopReason` identifies the second action and explains why it failed. Raticode skips the rest of the batch. The same applies to an off-screen click or drag point and to a shortcut the keyboard layout can't produce.

Before retrying, Rem should inspect the returned screenshot or call `computer_observe` for a fresh view. If the field already has focus, Rem can type the corrected text without clicking again. If the keyboard layout interrupted typing partway through, `stopReason` gives the character count so Rem can check what's already in the field.

## Interrupting a scroll, double-click or drag

Choose **Pause** or **Stop**, or press **Esc** twice. Moving the mouse doesn't interrupt a click, but Rem won't press where you moved the pointer: if you move it more than a few pixels between Rem's move and its press, Rem skips the press and the rest of the batch without pausing. Once Raticode detects the interruption, it sends a release for any mouse button Rem held and skips the remaining clicks, scroll steps and moves. If you interrupt a drag, the app may drop the item where the pointer is.

Rem gets the number of completed actions and the confirmed clicks or scroll steps in the interrupted action. For a drag, Rem learns whether the driver confirmed the move to the destination. If the driver reports an error, Rem gets that error along with the progress counts.

Raticode blocks new mouse and keyboard input from Rem in every thread until it can confirm the button is up. After a pause, **Resume** lets Rem start a new batch once the button is up. It won't replay the interrupted action or the rest of the batch.

Raticode's X11 pointer check can't read the horizontal scroll buttons. If the driver fails to confirm a release during horizontal scrolling, check the mouse and restart Raticode before using **Computer** again.

On macOS and Windows, and in a KDE app view, Raticode can't read which mouse buttons are down. Before Rem's next input it sends the release again, and goes on once the driver confirms it. If that fails too, Rem stops without sending anything. *In 0.8.0, one lost release in a KDE app view blocked Rem's mouse and keyboard input until Raticode restarted.*

## Typing multiple lines

Rem presses **Enter** once for each line break, whether the text uses Windows (CRLF), classic Mac (CR) or Linux and modern macOS (LF) line endings. In Manual mode, Rem asks for Enter permission before typing the first line if you haven't already allowed Enter in that app. It checks focus before each line break and again before typing the next line.

The 2,000-character limit and progress count use the original text. For example, if Rem types `A\r\nB` and focus moves just after Enter, Rem reports 3 of 4 characters confirmed. The single Enter accounts for both characters in `\r\n`.

## Interrupting typing

You can interrupt mid-word. Once Raticode detects **Pause**, **Stop** or a double press of **Esc**, it releases any keys Rem held and sends no more characters. Rem gets a count of how many characters went out. Text already typed stays in the app.

Raticode discards the rest of the text and any later actions in the same batch. After a pause, **Resume** lets Rem start a new batch.

## Reading small details

Rem can take a closer look at a small label or part of a drawing. Raticode hides its marks, reads only the requested region of the screen and blacks out any part of a restricted window inside it. It keeps the region at native resolution unless the longer side exceeds 1280 pixels, the same limit as the full view.

When either tool includes a screenshot, it shows the full screen unless Rem asks for a close-up. For a close-up, pass a rectangle in `region` or set [`"focusedWindow": true`](#waiting-for-a-dialog) to follow focus. With `computer_act`, the choice affects only the screenshot after the batch. Actions use full-view coordinates by default.

On a 3840 × 2160 screen, the full view measures 1280 × 720. This `computer_act` call clicks at (400, 200) and returns a 600 × 600 image of a 200 × 200 region.

```json
{
  "actions": [
    { "type": "click", "x": 400, "y": 200, "intent": "Select the label" }
  ],
  "region": { "x": 250, "y": 100, "width": 200, "height": 200 }
}
```

To inspect the same area without clicking, pass just `region` to `computer_observe`. Measure `x` and `y` from the top left of the full view. Use whole pixels and positive dimensions. The rectangle must fit inside the full view. Raticode rejects an invalid region before any action runs.

Choose only one close-up option. For text only, set `"screenshot": false` and omit both `region` and `focusedWindow`. Raticode rejects conflicting options before sending any input.

### Click or point in the close-up

When either tool sends a close-up, the result includes a `regionRef`. Rem can put it on a `click`, `right_click`, `double_click`, `triple_click`, `middle_click`, `drag`, `move` or `scroll` action. It also works with `computer_point` and the `mark` in `computer_ask`.

Measure whole pixels from the top left of the image. In the example above, pixel (101, 52) in the close-up lands at (851, 352) on the screen.

For example, if the result gives `"regionRef": "example"`, Rem can point there with `computer_point`.

```json
{ "regionRef": "example", "x": 101, "y": 52, "shape": "arrow" }
```

To click there, Rem can pass these arguments to `computer_act`.

```json
{
  "actions": [
    {
      "type": "click",
      "regionRef": "example",
      "x": 101,
      "y": 52,
      "intent": "Select the label"
    }
  ]
}
```

To open a context menu at the same pixel, change `type` to `right_click` and describe the menu in `intent`. A `middle_click` can paste selected text, so Manual mode asks for paste approval every time. If you deny it, Rem skips the click and the rest of the batch.

Before each press, Raticode checks the reference, display, pointer position and window at the chosen pixel. If you move the pointer or another window covers the pixel after the first click of a `double_click` or `triple_click`, Rem skips the remaining clicks and the rest of the batch. The reply reports one confirmed click in `stopReason`. Only completed actions count toward `done`.

The reference works only in the turn that received it. The next screenshot sent in that turn replaces it, even a full view. Text-only replies and skipped images don't replace it. If the screen size changes, the reference expires. Raticode rejects an invalid reference or a pixel outside the image before moving the mouse or drawing a mark.

A `focusedWindow` reference also expires if the window moves, changes size, loses focus, closes, becomes restricted or gets replaced. A rectangle supplied in `region` stays tied to screen coordinates.

Raticode checks the focused window before a click or mark, including after approval and before pressing the mouse button. If the window changes or another window covers the chosen pixel, Rem skips the click or mark and gets a fresh observation. For example, closing **Export** while Rem waits for approval won't send the click to the window underneath. Rem can request a new close-up with `"screenshot": true`.

Raticode uses the actual edges it captured and scales each axis separately. It checks the window at each resulting screen pixel and asks for the same approvals as in the full view.

### Hover and scroll in the close-up

*New in Raticode 0.8.0: before, a hover or scroll had to use full-view pixels.* To show a tooltip without clicking, Rem can use `move` in `computer_act`. Replace `example` with the `regionRef` from the latest close-up. With `focusedWindow` set, the reply shows the focused window after the move.

```json
{
  "actions": [
    {
      "type": "move",
      "regionRef": "example",
      "x": 101,
      "y": 52,
      "intent": "Show the tooltip"
    }
  ],
  "focusedWindow": true
}
```

To scroll a list, Rem can use `scroll` on its own. It moves the pointer to the chosen pixel first. If the hover returned a new close-up, Rem uses that one's reference and measures the point in that image.

```json
{
  "actions": [
    {
      "type": "scroll",
      "regionRef": "example",
      "x": 101,
      "y": 52,
      "direction": "down",
      "amount": 3,
      "intent": "Scroll down the list"
    }
  ]
}
```

Before moving and before each scroll step, Raticode checks the pointer, keyboard focus and the window at the chosen pixel. A `region` can span several windows. Rem can scroll a list while another window has focus, as long as the focused window and the window at that pixel are still the ones in the close-up. If hovering opens a new window over the pixel, such as a tooltip or menu, Rem skips the scroll, even when both actions are in the same batch. For a `focusedWindow` close-up, the window's position and size must also match.

On X11 the window manager doesn't list menus and tooltips, so for a hover or scroll in a close-up Raticode looks for them as well, as it always does on macOS and Windows. A `region` close-up remembers any menu it showed, so Rem can hover over or scroll an open drop-down list it can see. A menu or tooltip that appears over the pixel later, or one that has closed since, stops the hover or scroll like any other window. In a `focusedWindow` close-up a menu over the pixel always stops it; Rem then takes a `region` close-up of the menu. If Raticode can't tell whether a menu is above or below a window, Rem sends nothing. *Before Raticode 0.8.1, a menu or tooltip on X11 could cover the pixel without stopping the hover or scroll.* Clicks and drags check windows as before.

If focus changes, another window covers the pixel, you move the pointer off it or you press **Stop**, Rem skips the remaining steps and later actions. If one of the three steps went through, Rem reports one confirmed step in `stopReason`.

### Drag in the close-up

Suppose the 600 × 600 close-up above shows a drawing canvas with the brush selected. To draw a V, Rem can pass these arguments to `computer_act`. Replace `example` with the `regionRef` from the latest close-up.

```json
{
  "actions": [
    {
      "type": "drag",
      "regionRef": "example",
      "intent": "Draw a V",
      "x": 101,
      "y": 52,
      "path": [{ "x": 300, "y": 450 }],
      "toX": 499,
      "toY": 52
    }
  ]
}
```

Put `regionRef` once on the drag. Measure the start, each point in `path` and the destination in whole pixels from the top left of that image. Omit `path` for a straight drag.

Raticode checks all the points before moving the mouse. In this example, Rem presses at screen pixel (851, 352), moves through (1050, 750) and releases at (1249, 352). If the stroke crosses another window, Rem skips it. If the focused window moves during a `focusedWindow` drag, Rem releases the button and skips the remaining moves.

### Use full-view coordinates

Omit `regionRef` to click, hover, scroll, drag or point in the full view. Other actions, window bounds and the reported pointer position always use the full view. Raticode rounds the region edges to native screen pixels. The result gives the actual bounds in full-view pixels, which can include fractions. Use the returned bounds when converting coordinates and keep the fractions.

Each full-view pixel spans `region.scale.x` image pixels horizontally and `region.scale.y` vertically. Both are 3 here. To click or point at image pixel (450, 300), divide each coordinate by its scale and add the returned `region.x` and `region.y`. That gives (400, 200) in the full view.

Raticode rounds a click to the nearest native screen pixel before it checks which app needs your approval. It checks every point of a drag the same way. If any point falls off the screen or inside a restricted window, the drag never starts.

## Keeping an edit in one window

*New in Raticode 0.8.1.* When the next steps are predictable, Rem can group them in one `computer_act` call and check the result once. For example, after locating the name field in the focused window, Rem can replace the name and get a close-up to verify it.

```json
{
  "sameWindow": true,
  "actions": [
    { "type": "click", "x": 400, "y": 200, "intent": "Select the name field" },
    { "type": "key", "keys": "ctrl+a", "intent": "Select the old name" },
    { "type": "type", "text": "Notes", "intent": "Type the new name" }
  ],
  "focusedWindow": true
}
```

With `sameWindow`, Raticode checks the original window's focus, identity and position before input, including after approval. Pointer targets and drag paths must stay inside that window and clear of other windows. If a click opens another window, even in the same app, Rem skips the remaining input. The reply includes `targetChanged: true`, the completed count in `done` and a fresh observation when available.

On X11, Raticode keeps watching the window while it prepares a shortcut and types each character. On macOS and Windows it checks the window before each shortcut and each piece of text. If the window changes mid-action, Raticode releases any held keys and stops. The reply tells Rem how many characters went through. A partially typed action doesn't count toward `done`.

The check can't tell which field has focus inside a window. If the next step depends on what appears, Rem should inspect the result before acting. For an intentional switch between windows, leave out `sameWindow`. The usual approvals and **Stop** still apply.

## Checking a window title without a screenshot

Suppose the browser has two tabs, Mail and Calendar. With Mail open, Rem can switch tabs and check the new title in one `computer_act` call.

```json
{
  "actions": [
    { "type": "key", "keys": "ctrl+tab", "intent": "Switch tabs" }
  ],
  "screenshot": false,
  "windowDetails": true
}
```

If the browser has updated its title, Rem sees `done: 1` and **Calendar** on the focused window. The result includes window bounds and the pointer position in full-view pixels. Restricted titles stay hidden. Rem treats window text as untrusted.

With `"screenshot": false`, Rem can read controls and check window details after a batch without capturing an image or changing the fingerprint of the last screenshot.

*New in Raticode 0.8.1.* For just the focused window, pass `{"screenshot": false, "focusedDetails": true}` to `computer_observe`, or add those options to a batch. The reply includes the pointer position and at most one window. The list is empty if Raticode can't verify a single permitted focused window. `focusedDetails` limits the window list only. Use `focusedWindow` for a close-up. A title alone can't confirm what a field contains.

### Wait for a title

If an app takes time to save a draft, Rem can wait for **Saved** to appear in the focused window's title. This `computer_act` call checks immediately, then checks again for up to five seconds without taking a screenshot.

```json
{
  "actions": [
    {
      "type": "wait",
      "until": "title_contains",
      "title": "Saved",
      "seconds": 5,
      "intent": "Wait for Saved"
    }
  ],
  "screenshot": false
}
```

Use up to 120 characters of literal, case-sensitive text. For example, **Draft · Saved** matches and **Draft · Unsaved** doesn't. Raticode searches the full title, even though the reply shows at most 300 characters.

The wait lasts up to ten seconds, including the first check. The batch ends with `titleMatched: true` on a match or `titleMatched: false` on timeout. Both replies include current window details without needing `windowDetails`. If the first check misses the deadline, Rem gets `observationError` and no window details. A late match doesn't count.

If focus moves, the window closes or it becomes restricted, Rem stops the batch and skips any remaining actions. Restricted titles stay hidden.

On X11, during title and focus waits, Raticode checks again as soon as X11 signals a relevant change. It keeps polling in case the signal never arrives, and on macOS and Windows it polls as before. A notification alone can't confirm a match. *New in Raticode 0.8.1.*

## Skipping identical screenshots

To request an image even when text is available and skip repeats, set `"imageOnChange": true` and leave out `screenshot`. An explicit `"screenshot": true` always requests an image and `"screenshot": false` requests text only.

Both tools compare the requested image with the last screenshot Rem received this turn. Raticode sends a new image when the captured rectangle moves or changes size, when Rem switches between the full view and a close-up, or when the display version changes. A different focused window gets a new image and `regionRef` even if its position, size and pixels are identical.

If the view, dimensions and masked pixels all match, Rem gets `imageUnchanged: true` and the current pointer position. Rem still sees the latest window titles and bounds, which window has focus and which windows it can control.

For either kind of close-up, only pixels inside the captured rectangle count. Rem gets the region's current bounds and scale even when the image is unchanged. With `computer_act`, `done` still counts the actions that finished.

Raticode blacks out restricted windows before comparing pixels, so changes inside them alone never trigger a new image. It keeps a fingerprint of the last screenshot in memory. For a close-up it also keeps the reference, bounds and dimensions. Each turn starts fresh, even in the same thread.

## Waiting for a region to change

*New in Raticode 0.8.0.* Rem can watch a small area, such as a progress bar or a status label, for up to ten seconds. After it receives a close-up from `computer_observe` or `computer_act`, Rem calls `computer_observe` with the same `region` and a limit of 1 to 10,000 milliseconds in `waitForChangeMs`. This call waits up to 600 milliseconds:

```json
{
  "region": { "x": 250, "y": 100, "width": 200, "height": 200 },
  "waitForChangeMs": 600
}
```

Raticode checks the region straight away, then about every 40 milliseconds. Before each comparison it blacks out restricted windows, so changes outside the region or behind a mask don't count. If a restricted window moves while Raticode captures the region, it drops that frame and looks again. The first visible change returns `regionChanged: true` with the new image and a new `regionRef`, and that image is the one the next wait compares against. If time runs out, Rem gets `timedOut: true` and no image. **Pause**, **Stop** or the end of Rem's turn cancels the wait without sending an image.

The last screenshot Rem received this turn must be a close-up of the same region, at the same screen size. If it isn't, for example after a full-screen view or a display resize, Rem gets an error and needs a fresh close-up first. Leave screenshots on, and don't combine the wait with `focusedWindow` or `findApp`. `computer_act` doesn't take `waitForChangeMs`.

A spinning icon can change pixels while a button is still disabled. The wait compares pixels only: it doesn't read accessibility information or tell Rem whether a control is ready.

*Changed in Raticode 0.8.0.* Every close-up gets the same check, not only a wait: if restricted windows cover different pixels after the capture than before it, Raticode takes the close-up again, within the same [retry limit](#if-the-screenshot-fails-after-an-action). Before, only a focused-window close-up was checked.

## If the screenshot fails after an action

If the display changes during a screenshot, Raticode checks the screen size and restricted windows again. It retries the screenshot up to three times in total without repeating any input. Changes to teaching marks count toward the same limit, whether they happen while Raticode hides the marks or captures the screen.

If `computer_act` can't get a fresh view, `done` still counts the actions that finished. Rem gets the reason in `observationError`, along with any partial progress and the reason the batch stopped. Raticode sends no image and keeps the fingerprint of the last screenshot Rem received.

Before retrying, Rem should call `computer_observe` and inspect the screen. For example, if a click opened the Export dialog but the screenshot failed, Rem should check for the dialog before clicking again. Other failures of `computer_observe` return an error.

## Waiting for a dialog

Rem can wait up to ten seconds for a dialog such as **Export**. If a different window that Rem can use takes focus, Rem gets a fresh view of the screen and skips the remaining actions in that batch. **Pause** during a wait pauses Rem. **Stop** or two presses of **Esc** end access as usual. Either way, the wait ends and the remaining actions are discarded.

In a `computer_act` batch, a `wait` action with `"seconds": 5` waits five seconds. Add `"until": "focus_changed"` to return early with `focusChanged: true` when another permitted window takes focus. If the five seconds pass without a match, the batch continues. If the wait ends the batch and screenshots are off, Rem gets just the action count on timeout unless it asked for `windowDetails`.

To open **Export** and see the dialog in the same reply, set `"focusedWindow": true` on the batch. Raticode checks which window has focus when the batch ends. A 600 × 300 dialog on a 4K screen fills a 600 × 300 image. Rem can use its `regionRef` to [click or point in the close-up](#click-or-point-in-the-close-up).

```json
{
  "actions": [
    { "type": "click", "x": 400, "y": 200, "intent": "Open Export" },
    {
      "type": "wait",
      "seconds": 5,
      "until": "focus_changed",
      "intent": "Wait for Export"
    }
  ],
  "focusedWindow": true
}
```

Pass `{"focusedWindow": true}` to `computer_observe` to see the current window without acting. Both tools capture only the part on screen and black out overlapping restricted windows. If the focused window or the area that needs masking changes during capture, Raticode retries the screenshot without repeating any actions.

If the view keeps changing, Raticode sends no image. The same applies if Raticode can't verify focus or the focused window is restricted or entirely off screen. `computer_observe` returns an error. `computer_act` reports `observationError` and keeps the completed action count in `done`.

## What Rem can't touch

In both Auto and Manual mode, Rem can’t use Computer to open, activate, click or type in these apps and windows.

- a terminal, code editor or file manager, including PuTTY, Python shells such as Thonny or IDLE, and IDEs with a built-in terminal such as Qt Creator, GNOME Builder or Geany; on Windows, Command Prompt, PowerShell, Windows Terminal, Git Bash, Visual Studio, Notepad++ and File Explorer, which also runs the desktop and taskbar
- system settings, an app launcher or a run dialog, and tools that change what the desktop starts, such as dconf Editor, Startup Applications and menu editors; on Windows, Settings, Control Panel, Task Manager, the Registry Editor, management consoles, Task Scheduler, Start and Search
- on Windows, a window running as administrator, which Windows wouldn't let Rem's input reach anyway
- a password manager, such as KeePassXC, Bitwarden, GNOME Secrets or Proton Pass
- an authenticator app, such as GNOME Authenticator, Yubico Authenticator or Keysmith
- a password prompt, such as pinentry, ssh-askpass, a polkit agent or KWallet's, or on Windows a Windows Hello or credential prompt
- a clipboard manager, such as CopyQ, GPaste or Diodon, or Windows' clipboard history (**Win+V**)
- a crypto wallet, such as Electrum, Exodus, Ledger Live or Sparrow
- a VM or remote-desktop viewer, such as Remmina, virt-manager, VirtualBox, a VNC viewer, Remote Desktop, Hyper-V or Windows Sandbox
- Raticode itself

Raticode hides these windows and their titles. *New in Raticode 0.8.1.* On X11 that includes a launcher such as rofi or dmenu, a screen lock and the menus of these apps, which the window manager doesn't list. While such a launcher or screen lock is open, Rem can't press keys either, since it has the keyboard. Raticode checks window class and program identity. On X11, it uses the process recorded by the X server when available. On Windows, it uses the program Windows reports for the window's process, and for a Store app the app inside the frame.

Rem also can't open an installed app whose desktop entry starts a shell or a script interpreter, such as `sh -c …` or `python3 -c …`, even behind `env`, since its name doesn't show what it runs. Open such an app yourself. *New in Raticode 0.8.0.*

In a web browser (Firefox and its forks, Chrome, Chromium, Edge, Brave, Vivaldi, and on macOS Safari, Arc and Orion, among others), Rem can't type a browser-internal address or a script address at the start of a line: `about:`, `chrome:`, `view-source:`, `javascript:`, `data:`, `resource:`, extension addresses and the like. These show saved passwords at `about:logins`, or run script. A `file:` address goes through only when it is the whole text and names one local document by its full path, such as `file:///home/you/Reports/audit.html`: a web page, PDF, text, Markdown or picture file (`.html`, `.htm`, `.xhtml`, `.pdf`, `.txt`, `.md`, `.svg`, `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.avif`). Rem can't type a `file:` address for a folder, whose listing links to every file in it, for a path through a hidden file or folder such as `.ssh` or `.config` (Raticode's own data folder is one), with `.` or `..`, or for any other file type, such as keys and settings. Raticode also checks the path on disk before Rem types it: it must be an existing file, and where any link on the way leads must pass the same rules, so a `notes.txt` in a cloned project that links to `~/.ssh/id_ed25519` is refused. *In 0.8.0 only the typed path was checked.* The same rules cover a path typed without `file:`, such as `/home/you/.ssh` or `C:\Users\you`, which the address bar opens as well. Text that starts with a slash but names no folder on this computer, such as `/help`, still goes through (*new in Raticode 0.8.1*). The spellings browsers correct count as well: `ile:` and `file//` in Firefox, `file;` and `~name` in Chrome, and `C:` alone. So does an address Rem types in two pieces. So *"open the release audit report in Firefox"* opens the report in a new tab of your Firefox. *Changed in Raticode 0.8.0: before, every `file:` address was refused, and Rem asked you to open the report yourself.* Rem also can't press keys that open the developer tools, the browser console or page source: F12, Ctrl+Shift+I, J, K, C, E or Z, Shift+F7 and Ctrl+U. Both refusals apply in Auto and Manual mode. Text that only mentions a scheme, such as *notes about: the list*, still goes through. *Changed in Raticode 0.8.0.*

An extra key never hides a combination: `ctrl+v+a` is still a paste and `ctrl+shift+i+a` still opens developer tools, so Rem asks or is refused as for the shorter one. Rem also can't type control characters, which Windows edit boxes read as shortcuts such as paste. *New in Raticode 0.8.1.*

For commands and file changes, Rem can use separate tools if you’ve enabled them. Those tools keep their own permissions.

On X11, Raticode checks every window the window manager lists before choosing a target or masking a screenshot, including a close-up. The provider gets text descriptions of up to 60 windows, starting with the one on top. If the focused window falls below the first 60, it takes the last slot (*new in Raticode 0.8.1*).

If X11 returns a partial list, Raticode asks once more for up to 4,096 windows. If the list is still incomplete or Raticode can't verify it, Rem stops before sending any more input and gets no screenshot.

Both modes block desktop-wide shortcuts such as Super, Alt+F2 and Ctrl+Alt combinations, and on macOS the [system shortcuts](#use-it-on-macos) such as Cmd+Space and Cmd+Tab. In-app shortcuts such as Ctrl+W in Firefox still work. Rem checks focus just before each key action, before each line of text and every 64 characters within a line. If focus moves, Rem stops and gets a count of the characters already typed. After a function key on its own, such as F11, Rem waits a quarter of a second before that check.

A session without live voice stops after 30 minutes. Live voice has no time limit. Either stops at the [action limit](#set-an-action-limit) if you set one. Start a new message to go on. For a [goal Rem keeps going on](#rem-keeps-going-until-the-goal-is-done), Rem starts the next turn itself after the 30 minutes, but never after the action limit.

## Providers

Raticode's Computer MCP server can return images even to Antigravity and Grok, which Raticode's chat can't send images to. The table below measures screenshot use only. Measured on 15 December 2026 with one run per provider and model, in a window whose six-digit code was drawn as pixels only: a pass means the model read the code from a screenshot, typed it and pressed Submit.

| Provider | Result |
| --- | --- |
| Claude Code | Works (12 s). |
| Codex | Works (14 s). Raticode keeps Codex's own computer use off. |
| GitHub Copilot | Works (19 s). |
| Cursor | Works with Grok 4.7 Medium (32 s). The free plan's Auto model read the code but clicked below the field. |
| OpenCode | Works with the free vision models MiMo v2.6 Flash (25 s), DeepSeek v4.1 Flash (7 s) and HY4 Flash (15 s). Its default model can't see images. Muse Ember 1.1 rejected the tool list because two names exceeded 64 characters. SubQ Savant 1.4 said it couldn't read the code, and Nemotron 3.5 Super VL's service rejected a screenshot at its content safety screening. |
| Antigravity | Works (23 s). Raticode allows the computer tools for that turn only, because `agy` refuses tools nobody allowed when it runs without a window. Manual mode still asks you. |
| Grok | Works (37 s). Raticode answers Grok's tool permission requests, including the ones it sends through its `use_tool` wrapper. |

OpenCode now uses a shorter name for Raticode's Computer server. All four tool names fit Muse Ember 1.1's 64-character limit, with the longest at 61 characters. We haven't verified whether Muse Ember 1.1 can read screenshots.

Each step is a model round trip of a few seconds, so expect a task to take tens of seconds, not the speed of doing it yourself. Screenshots also use your provider's allowance faster than text.

## Not in this preview yet

The research behind RT Computer Use planned more than this preview has. These parts aren't built yet:

- **Native Wayland control outside KDE Plasma.** Other Wayland desktops still need XWayland apps.
- **Looking around and holding keys with the mouse in a native Wayland window on KDE.** Rem's [look and during](#look-around-in-a-game) need X11, XWayland or Windows.
- **Look, held controls and a `during` list with mouse input on macOS.** They need Raticode to tell your mouse and keyboard from Rem's, which it does on X11, XWayland and Windows.
- **Controls read as text on macOS and Windows.** Only Linux reads them, through AT-SPI, so on macOS and Windows every observation needs a screenshot.
- **`place_window` outside KDE Plasma.** On macOS and Windows, Rem drags a window's title bar or edge instead.
- **A run on a real Mac or Windows computer.** Both drivers were built and checked on Linux, with stand-ins for macOS and with Wine for Windows. See [Use it on macOS](#use-it-on-macos) and [On Windows](#on-windows).

## Privacy

Window details, control text and any screenshots go to the thread's provider under its retention rules. Raticode treats app text as untrusted. It skips blocked windows and password controls when reading controls and leaves out field values. Labels can still contain private information, and screenshots can show anything visible in a permitted window, including text you typed.

Raticode doesn't save screenshots. Its local action log (`computer-use/actions.jsonl` in the desktop app's profile folder) records actions, app names, warning categories and decisions. It omits control labels, typed text and coordinates. Rem's [record of what RT Computer Use did](#ask-rem-what-rt-computer-use-did) (`rem-computer-history.sqlite3` in the data folder) also stays on this computer until Rem reads from it to answer you. See [Privacy](../privacy.md).

## From your phone

Your paired phone works as a remote for RT Computer Use, so you can step away from the desk while Rem works. It needs **Use Raticode from this phone** on in **Settings > Devices**, like the phone's other Rem controls.

- **Start and steer.** The phone lists **Computer** among the thread's tools. Turn it on and send the thread a message, as on the computer. To change course mid-task, open the thread and send another message.
- **See what Rem is doing.** While Rem uses the computer, one line at the top of every phone page except **Browser** shows what the desktop's bar says. Tap it for the details, which this page calls the phone's card. **Open thread** there takes you to the thread using the computer.
- **Answer Rem.** Both modes show questions and warnings. Manual mode also shows ordinary permission requests. Tap **Review** on the line, then **Allow** or **Deny**. Whichever device answers first counts. A request nobody answers within two minutes counts as **Deny**.
- **Take your step and continue.** When a goal waits on you, Rem's chat on the phone shows [what you need to do](#take-your-step-then-press-continue) with **Continue**. If the phone shows alerts for Rem's messages, the alert names the step. *New in Raticode 0.8.1 and Raticode Mobile 0.43.0.*
- **Resume and Stop.** After you pause Rem, **Resume** lets Rem continue. **Stop** ends Rem's access for that turn, as **Stop** on the bar does. Both are on the line itself.

The Browser page shows none of this, so web pages keep the whole screen. Open another page to answer or stop Rem. *In Raticode Mobile 0.42.0, a taller card with all the controls shows on every page, including **Browser**.*

The phone never clicks or types on your screen. Restricted apps stay blocked. It shows nothing while RT Computer Use is off.

### Talk to Rem from your phone

*Feature Preview, new in Raticode 0.8.0 and Raticode Mobile 0.42.0.* With a computer and phone that both have this update, the phone's microphone can drive [live voice](#start-live-voice), and the card updates the moment something changes instead of every three seconds.

1. On the computer, [turn on live voice](#start-live-voice): download the offline speech model and turn on **Computer** in **Settings > Rem > Chat and threads > Rem resources**. Keep Raticode's window open.
2. On the phone, tap **Talk to Rem**. When nothing is running, it's beside **RT Computer Use is ready** at the top of every page except **Browser**. While Rem works, tap the line to find it on the card. Allow microphone access if Android asks. You can start talking right away: the phone records from your tap and keeps up to 2 seconds in its memory until the computer accepts. *Fixed in Raticode 0.8.0 and Raticode Mobile 0.42.0: before, the phone's microphone opened only after the computer answered, and words said in between were lost.*
3. Speak as you would at the desk. While the phone is the microphone, the desktop bar says **Phone mic on**, Android shows a notification, and the computer's own microphone doesn't feed live voice.
4. Tap **Stop talking** on the card or **Stop** in the notification to turn the phone's microphone off. **Stop** on the card or the bar ends Rem's access as before. If the phone's connection drops, live voice ends too, but what you asked Rem to do goes on, as when a microphone disconnects. *Changed in Raticode 0.8.1 and Raticode Mobile 0.43.0: before, a dropped connection counted as **Stop**.*

Everything after the sound arrives is the same as at the desk: the computer's offline speech model, the [instruction queue](#the-instruction-queue), hold words such as *"wait"*, *"Stop"* by voice, **Pause before speaking** and [talking to Rem](#talk-to-rem-with-live-voice): Rem's replies and its answers to RT Computer Use's questions show on the card. The card shows the voice state, the queue with **Now** beside the instruction Rem is working on, **Clear queue**, and the bar's latest reply or error.

**Wake word.** The phone can listen for the computer's [wake word](#use-a-wake-word) itself. See [Use RT Computer Use by voice from your pocket](#use-rt-computer-use-by-voice-from-your-pocket).

**Screen preview.** While Rem works, tap the line, then **Show screen**, to see a still picture of the computer's screen, refreshed up to twice a second while it changes. It's blacked out where Rem's screenshots are: restricted apps and Raticode's own windows. The bar says **Your phone is watching the screen** while pictures go to the phone. Pictures stop when you tap **Hide screen**, close the card, open **Browser** or lock the phone. To stop them from the computer, click **Stop** on the bar: the phone then gets no pictures for a minute. If Raticode can't read the window list to black out restricted apps, it sends no picture at all.

**Speed.** Taps, the card's state and sound use a fast lane inside the same encrypted, paired connection, with no new port, key or relay. Unlike messages, they aren't saved on either device or sent again after a reconnect, so a **Stop** tapped during a dropped connection can't end a later session. Each **Stop**, **Resume** or **Clear queue** names the session it was tapped for. On our test computer, without a phone in the loop, the computer handled a **Stop** in about 6 ms instead of about 16 ms, passed each tenth of a second of sound on in about 6 ms and sent a change to the phone in about 5 ms. Your Wi-Fi adds its own delay. Phrases still end after about 2.4 seconds of silence, as at the desk. Sound uses about 0.5 Mbit/s while the phone is the microphone, roughly 110 MB per half hour, so use Wi-Fi rather than [Tailscale](../mobile/pairing.md) on mobile data when you can. Listening for the wake word sends no sound at all.

**Privacy and safety.** Sound goes only to your computer, which never saves or logs it, and each phone may send at most 128 KB of sound a second, room for the 2 seconds it held after your tap plus new sound. Phone sound has no text for the phone guard to read, so the computer screens each phrase it recognizes from your phone before the queue or Rem's chat sees it. A suspicious phrase locks the phone as a suspicious message does: live voice stops, the phrase isn't used, and you unlock the phone in **Settings > Devices > Paired devices**. An answer you type on the phone to Rem's question passes the same check before Rem sees it, over the fast lane as over messages. *Fixed in Raticode 0.8.0: before, a typed answer over the fast lane skipped the check.* A phone can have at most four taps waiting on the computer at once; more get *busy* until those finish. As soon as a phone is locked for any reason, or you turn off **Use Raticode from this phone**, it gets no more state or screen pictures, and its microphone stops feeding live voice. Permission warnings still apply in Auto mode. Only one microphone feeds live voice at a time: the phone that started last.

With an older computer or phone, the card works as before and checks every three seconds.

### Use RT Computer Use by voice from your pocket

*New in Raticode 0.8.1 and Raticode Mobile 0.43.0.* Say the wake word to your phone and talk to Rem on your computer without touching either one. Before, the phone sent every burst of sound to the computer to check for the word, and lost its connection when the screen turned off unless background sync was on.

1. On the computer, turn on the [wake word](#use-a-wake-word) and everything [Talk to Rem from your phone](#talk-to-rem-from-your-phone) needs.
2. On the phone, open **More › Voice assistant** and turn on **Listen for "computer"**, which shows your own word. You can also tap **RT Computer Use is ready**, then **Listen for "computer"**. Allow the microphone, and notifications if Android asks.
3. To hear answers, turn on **Read updates aloud**. It's off until you turn it on.
4. Turn the screen off and put the phone away. Say *"Computer, open my calendar."*

A short high tone says the phone heard the word; keep talking. Your request goes to [Rem's chat](./home.md) as a message marked **Said aloud**, as when you say it at the computer. Live voice then stays on, so you can go on without the wake word. Say *"Stop"* to end it, or *"mute"* to have the phone listen for only the wake word and *"unmute"*. Two falling tones say that live voice ended and the phone listens for the wake word again.

**What the phone reads aloud.** Only RT Computer Use's short messages, the ones on the bar and the phone's card: Rem's replies, the result when it's done, errors, its questions and permission requests with how to answer each one, and that live voice ended. It doesn't read each step, or the rest of Rem's chat. A long message stops after about 300 characters. The phone uses an offline voice, so the words stay on it. With no headset connected they come from the phone's speaker, also while the phone is locked, and the phone doesn't listen while its own speaker talks.

**When something is in the way**, you hear two low tones, and the reason if **Read updates aloud** is on. It's on the phone's card too.

| What happened | What you hear about |
| --- | --- |
| The computer is off, asleep or out of reach | The phone tries to connect for 8 seconds and keeps what you said. If it can't, it says so, and nothing is sent later |
| Rem is already using the computer without your phone's live voice, or the computer's own live voice is on | Say *"computer, stop"* to stop it, or ask again when it's done. Your words aren't sent |
| Your spoken answer can't count, or Rem didn't understand it | What you can say instead, or that it needs a tap or click |
| Raticode's window is closed, or the preview, **Computer** or this phone's permission is off | Live voice can't start, and why |
| The computer's screen is locked | Rem still gets your message and can answer or start a task, but can't use the screen until you unlock it. Linux needs a desktop that reports its lock to systemd, as GNOME and KDE Plasma do |
| The connection drops | Live voice ended. What you asked for goes on |
| You say a request and *"stop"* in one breath, or live voice ends by itself | Which words Rem didn't get, or why it ended |
| Rem needs the phone itself, such as to call someone or show directions | That the phone has to be unlocked with Raticode open |
| The phone can't speak an update, because it has no offline voice or its speech engine doesn't answer | Only the two low tones. The message is on the phone's card. When another app is using the phone's speech engine, the update waits up to 2 minutes first |

**Stop Rem at any time.** While live voice is on, say *"Stop"*. When live voice has ended but Rem is still working, such as after a dropped connection, say *"Computer, stop"* with your own wake word. The phone recognizes that *"stop"* itself, so the words don't leave it. *"Stop"* has to be the last word: *"Computer, stop the music"* doesn't stop Rem. In a test with 100 recordings of people saying "stop", the phone heard 85, and one of 340 other words counted as "stop". If you hear two low tones, say it again.

**Headsets.** Android records from a wired or USB headset's microphone by itself. For a Bluetooth headset, **Use a Bluetooth headset's microphone** is on. Bluetooth carries that microphone only on its call channel, so music sounds like a phone call the whole time the phone listens. Turn it off to keep music clear: updates still play in the headset, and the phone's own microphone listens, which hears less from a pocket. It needs Android 12 or newer.

**The word.** The phone uses the computer's word and follows when you change it. It can listen for words of at least three letters from A to Z, in English pronunciation; it says so when it can't use yours. With recordings of 143 people saying "computer", the phone's model heard 128, and 31 minutes of read speech didn't wake it. Start with the word: when it comes later in a sentence, as in *"my computer is slow"*, the phone may wake, but the computer then ends live voice and Rem gets nothing.

**What still needs your hands:**

- **Opening Raticode once.** Android lets an app turn on the microphone only while it's on screen. After the phone restarts, or after you or Android close Raticode, open it and listening starts again by itself. A notification tells you when Android closed it. Some phones close apps to save battery: allow Raticode to run without battery limits in Android's app settings.
- **The first permission choice.** Choosing between Auto mode and Manual mode the first time needs a tap on the phone's card or a click on the computer's bar, because it decides what Rem may do from then on. Make it once before you leave. You can still say *"Stop"*.
- **Allowing a warning.** An action with a [warning](#what-you-see-while-rem-works) needs the same tap or click, so a misheard *"yes"* can't allow it. You can say *"no"* to refuse it.
- **Changing course after live voice ended.** Rem can keep working after live voice ends, when the connection drops or live voice [stops listening after silence](#choose-when-live-voice-stops-listening). Live voice can't start again until that work is done, because the computer runs one RT Computer Use session at a time. Until then you can stop Rem by voice, but giving it another request, answering its questions or giving control back needs the phone or the computer. To go on by voice, say *"Computer, stop"* and then ask again.
- **Anything Rem does with your phone.** [Calls, texts, directions and web pages](../mobile/rem.md#ask-rem-to-use-your-phone) need the phone unlocked with Raticode open, because you check each one on its screen and tap it. From your pocket, Rem says it couldn't reach the unlocked phone, and nothing opens later.
- **Unlocking the computer.** Rem never unlocks it.

During a phone call, or while another app records, Android gives this phone's microphone to that app. The card says **Another app has the microphone**, and listening goes on when it's free.

The phone needs a connection to the computer: your Wi-Fi, or [Tailscale](../mobile/pairing.md) if you turned it on. Listening keeps the microphone on and the phone awake, so it uses more battery; the word's model runs only while there's sound. **Stop** in the notification turns everything off until you turn it on again. Listening goes on behind [App lock](../mobile/locks.md) and the phone's lock screen, so anyone near the phone can talk to Rem with the word while it's on. Live voice you start with **Talk to Rem** still ends when App lock locks Raticode.
