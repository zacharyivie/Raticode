---
title: Privacy
description: What this website and the Raticode apps collect, where your data stays, and which outside services they contact.
pageClass: docs-layout
---

# Privacy

Raticode has no account, no sign-up and no Raticode server. Neither this website nor the apps send usage analytics.

## This website

- The site has no analytics, tracking scripts, cookies, ads or forms. Fonts and images are served with the site, not loaded from other services.
- Your browser keeps the light or dark appearance you choose in its own local storage. Search runs in your browser against an index that ships with the site.
- The site is hosted on GitHub Pages. GitHub receives your IP address and request details when you load a page, as described in the [GitHub General Privacy Statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).
- Download links and **Edit this page on GitHub** go to GitHub, and the links to issues and releases do too.

## The desktop app and CLI

- Projects, workflows, threads, run history and settings stay in your project folders and Raticode's data folder on your computer. [Permissions and local data](./advanced/security.md) lists where.
- Rem and agent nodes send your prompts and the files you give them to the AI provider you set up, under that provider's account and terms. See [Provider setup](./setup.md).
- **Check for updates** (in **Settings > General**, on by default) asks GitHub whether a newer release exists when Raticode starts and, from 0.5.5, every 10 minutes while it runs. GitHub sees your IP address and Raticode's version. Turn it off to check by hand.
- **Download offline model** in **Settings > Devices** downloads the offline speech model from the sherpa-onnx project's releases on GitHub, only when you click it. GitHub sees your IP address. Dictation itself never goes online.
- **Enable related-meaning search** in a brain's settings downloads the `BAAI/bge-small-en-v1.5` model from Hugging Face (huggingface.co) the first time a search or index needs it. Hugging Face sees your IP address. After that the model runs on your computer, so your notes and searches stay there unless you choose cloud embeddings. Raticode turns off the usage telemetry of ONNX Runtime, which runs the model, and of Hugging Face's download library.
- Web pages you open in the integrated browser, HTTP request nodes and the tools you connect contact the sites and services you point them at.
- [jev nodes](./nodes/jev.md) (from 0.5.5) send their question and the text they classify to TypeSafe's Jev service, under your TypeSafe account and terms. Nothing is sent until you save a Jev key and run such a node.
- [Social posts](./advanced/posts.md) send a post to Discord, X, LinkedIn, Facebook or YouTube only after you approve it, under your account on that platform and its terms. Account logins stay in your system keychain.
- Dictation records only after you press the microphone button or a dictation shortcut, including **Dictate to Rem from any app** (off by default), and a listening panel or the message box shows while it records. Speech is recognized on your computer; audio and the words heard are never logged. [Dictation](./rem/attachments.md#dictate-a-message) explains where the words go.
- **Show Rem your screen** (off by default) takes one screenshot only when you click the screen button in Rem's message box or press its shortcut, and shows it there so you can remove it before sending. It goes to Rem's chat provider for that one reply, isn't saved or logged, and the chat keeps only the screen's or window's name. Raticode never captures your screen in the background. See [Show Rem your screen](./rem/attachments.md#show-rem-your-screen).
- **RT Computer Use** (a Feature Preview, off by default) sends window details and visible controls in the focused, permitted window to the thread's provider. Control text excludes password controls and field values, but labels can contain private information. Rem also gets screenshots on request, for visual content or when the scan is incomplete or lacks useful labels. Setting `screenshot: false` keeps that call text-only. Screenshots can show typed text. Raticode blacks out blocked windows, including its own, and doesn't save screenshots. Its local action log records actions, app names, warning categories and decisions. So that [Rem can tell you what it did](./rem/computer-use.md#ask-rem-what-rt-computer-use-did), Raticode also keeps your instructions, its steps, commands, window titles, questions with their answers, and its replies on this computer for up to 90 days, without typed text or what commands printed. What Rem reads of it goes to your chat model's provider. With its **Wake word** on, the microphone stays on and the last 10 seconds of sound stay in memory, never on disk. Speech goes only to Raticode's offline speech model on this computer until it hears the wake word; see [Use a wake word](./rem/computer-use.md#use-a-wake-word). Muting live voice stops it listening: the microphone turns off, or with the wake word on, only the wake word and *"unmute"* are checked; see [Mute live voice](./rem/computer-use.md#mute-live-voice). See [RT Computer Use](./rem/computer-use.md#privacy).
- When the app crashes, it shows the crash report on screen. **Open an issue** opens a pre-filled GitHub issue in your browser for you to read and edit, and nothing is sent unless you submit it. The issue shows your home folder as `~` and the app's own files from `app.asar/`, so it doesn't name your account; **Copy error details** keeps the full paths. **Help › Report a Problem** also opens a new issue for you to edit and submit, filled in with only the Raticode version, operating system, architecture and Electron version.

## Raticode Mobile

This section is the privacy policy for the Android app (`dev.raticode.mobile`), including copies installed from Google Play. In the app, it opens from **More › Privacy policy**.

The app has no account, ads, analytics, crash reporting or Raticode server. Its own messages go only to computers you pair it with, over your Wi-Fi or, if you turn it on, your own Tailscale network, encrypted end to end. [Pair and connect](./mobile/pairing.md) explains what each paired computer can see and do.

### What goes to your paired computer

What your phone sends depends on the feature you use.

- Chat messages, and files you attach or share to Rem (pictures, videos, PDFs, text; up to 10 MB each).
- Voice mode and dictation recognize speech on your phone. When you send a message this way, your computer receives the words. The audio stays on your phone.
- **[RT Computer Use](./rem/computer-use.md#talk-to-rem-from-your-phone)** (Feature Preview, new in Raticode 0.8.0 and Raticode Mobile 0.42.0) uses the microphone differently. Tap **Talk to Rem** on its card to stream audio over the encrypted connection to your paired computer. Its offline speech model recognizes your words. Neither device saves this audio.
- If you turn on **Listen for** with your wake word, the phone's microphone stays on, with the screen off too, and a speech model on the phone listens for the word. The last 4 seconds of sound stay in memory, never on disk, and none of it leaves the phone before the word. After the wake word, live voice sends what the microphone hears to your computer until it ends or is muted. Tap **Stop** in the microphone notification to turn it off. *In Raticode Mobile 0.42.0 and older, the phone sends bursts of sound so your computer can check for the wake word, and nearby conversations can reach the computer even if nobody says the word.*
- If you turn on **Read updates aloud**, the phone speaks RT Computer Use's short messages with an offline voice, also while it's locked. People near the phone can hear them unless a headset is connected.
- With **Let Rem read your screen** turned on (off by default), the text of the app on screen, only for the message where you tap the screen button. Password fields and the lock screen are skipped.
- A page's title, address and selected text when you use **Ask Rem** in the browser.
- *New in Raticode 0.8.1 and Raticode Mobile 0.43.0.* For [phone tools](./mobile/rem.md#ask-rem-to-use-your-phone), the match status and the outcome of the action. Your request still goes to Rem. The phone sends no contact entries or selected numbers. Tool requests and results travel over the paired connection and are never queued for replay.
- A random ID for the phone, made at pairing. No name, number, location, contacts or device model.

What your computer does next, such as passing your words to an AI provider, follows the desktop sections above.

### What stays on the phone

- Pairing keys, chat history (up to 32 MB), the send queue and browser tabs, history and bookmarks are encrypted with keys held in Android's Keystore.
- **People Rem can reach** keeps the name and number of each contact you pick, encrypted, and never syncs them.
- Parts of files you opened from your computer, and their thumbnails, are kept encrypted so they open again quickly. *New in Raticode Mobile 0.43.0.* **More › Storage** lists them, limits how much room they take and removes them.
- Settings, and website cookies and storage, stay in the app's private storage.
- The app is excluded from Android's cloud backup and device-to-device transfer.

### Permissions

| Permission | Used for |
| --- | --- |
| Camera | Scanning the pairing QR code. Chat photos come from your camera app |
| Microphone | Voice mode and dictation on the phone, and RT Computer Use live voice and wake word detection on the phone. Web pages ask each time |
| Phone and SMS | Calls and texts you dictate to people you saved, after a countdown you can cancel. Texts go directly only while Raticode is your digital assistant; otherwise a draft opens. Raticode never reads texts or call logs. *New in Raticode 0.8.1 and Raticode Mobile 0.43.0.* A call or text requested by Rem needs a tap on the unlocked phone |
| Contacts | *Off by default in Raticode Mobile 0.43.0.* Turn on **Search Android contacts** in **People Rem can reach** to search contact names on the phone. Turn it off to search only saved people. The Android picker works without this permission. With the RT Computer Use microphone, **Search once** allows a lookup for one name in one voice request. Wake listening grants no access |
| Notifications | Rem's replies, alerts and task progress, and at most one update reminder a day |
| Install unknown apps (from Raticode Mobile 0.35.0) | **Update Raticode** hands the verified update to Android's installer, which asks you to confirm. Android asks you to allow it first. The Google Play build doesn't have it |
| Biometrics | App lock and child lock ask Android to confirm it's you. Raticode only gets yes or no |
| Network and foreground services | Syncing with your computer, keeping browser audio playing and keeping the microphone on for RT Computer Use when you choose |

The app has no location permission, and web pages asking for your location are refused.

### Other services the app can contact

- **Websites you open** in the built-in browsers, over your phone's own connection. The browsers check pages with Google Safe Browsing, and the engines (Android WebView and Mozilla GeckoView) may fetch their own security updates.
- **GitHub**, from Raticode Mobile 0.35.0, while Raticode is on screen: every 10 minutes it reads the list of phone release tags (usually an unchanged answer), and the release details when one is newer. **Update Raticode** downloads the APK and its release checks from GitHub. GitHub sees your IP address and the app's version.
- **Mozilla's add-ons site** (addons.mozilla.org), when you search for or import Firefox add-ons. Your search words or the collection name are sent.
- **Your phone's speech service**, only if you tap **Download offline speech**, to fetch its language model.
- **Other apps** you open from a card, a command or a link on a web page, such as your dialer, messaging, maps, calendar or clock. They handle what you do there.

### Deleting your data

- **Forget this desktop** deletes that computer's pairing keys, history, queue and cached files from the phone.
- Remove people under **More › People Rem can reach**, and browsing data with **Clear browsing data** in the browser menu.
- Uninstalling the app deletes everything it stored. Copies on your computer follow the desktop's settings.

### Children

Raticode is a developer tool for adults. It isn't directed at children.

## Changes

Every change to this policy is public in [this page's history on GitHub](https://github.com/zacharyivie/Raticode/commits/main/website/docs/privacy.md). The app links here, so it always opens the current version.

## Questions

Email [support@raticode.dev](mailto:support@raticode.dev), or see [Support](./support.md).
