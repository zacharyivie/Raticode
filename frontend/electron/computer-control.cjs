// RT Computer Use (Feature Preview): Rem's hands on this computer's screen, mouse and
// keyboard, for every provider. The backend asks for a capability bound to one thread
// while that thread's Computer switch is on, hands it to the turn's MCP server
// (gofer/ui/computer_tools.py) and revokes it when the turn ends. Everything a provider
// asks for passes the gate here first:
//
// - One thread controls the computer at a time; another gets an error naming it.
// - Terminals, code editors, file managers, password managers, authenticator apps,
//   password prompts (pinentry, ssh-askpass, polkit agents, KWallet), clipboard managers,
//   crypto wallets, system settings, app launchers and run dialogs, VM and remote-desktop
//   viewers, and Raticode itself are masked and reject input in both modes.
//   Neither mode permits desktop-wide shortcuts.
//   Warning prompts always require a human answer, even in Auto mode.
// - Keys and typing go to the focused window, checked again right before each one and
//   before each line or 64-character piece of typed text, so a click, an approval wait
//   or a drop-down terminal sliding in can't redirect them.
// - In Manual mode the first action in each app (for a drag, both the app it starts in and the one it
//   ends in), the first Enter (a key or a typed newline) in each app, and any action
//   whose stated intent sends, deletes, pays or changes a password, wait for the user's
//   OK on the on-screen bar. Clicks and drags recheck their windows after that wait.
// - In Manual mode a paste (ctrl+v, ctrl+shift+v, shift+insert or a middle click) waits for an OK every
//   time, even in an app the user allowed, since the clipboard may hold what the user
//   copied: a password, a message. The one exception is a ctrl+v or shift+insert right
//   after Rem's own ctrl+c or ctrl+x, while X11 says the same window still owns the
//   CLIPBOARD and the user hasn't moved the mouse to take over since. A middle click
//   pastes the PRIMARY selection, which Rem never sets, so it always asks; so does any
//   paste when the clipboard's owner can't be read.
// - Auto mode allows those permissions, never a question or a blocked target.
// - Moving the mouse outside a prompt pauses Rem until the user gives control back with Resume,
//   Continue or, in live voice, a spoken "continue"; Rem's next input waits for that instead
//   of asking. Stop, Esc twice within a second, or answering Stop to Rem's question ends its access.
// - In live voice a spoken yes or no answers Rem's question or an approval. Allowing a warning
//   and the first permission choice still need a click.
// - A session without live voice has a time cap; live voice runs until the user stops it or
//   its quiet timeout ends it. Each has an action cap when the user sets one in Settings. The action log keeps action and app
//   names and fixed warning reasons, never typed text, coordinates or screenshots.
const { warningReason, actionWarning } = require("./computer-intent.cjs");
const { computerApps, matchesApp } = require("./computer-apps.cjs");
const { MAX_INSTRUCTIONS, createInstructionQueue } = require("./computer-instructions.cjs");
const {
  APP_PATIENCE_MS, APP_POLL_MS, APP_SETTLE_MS, APP_STALL_MS, APP_WAIT_SECONDS, LAUNCH_WAIT_MS,
  appWindowsKey, elapsedLabel, pixelPrint, titleProgress, waitingStatus,
} = require("./computer-patience.cjs");
const { LINGER_MS, drawingRequest, normalizeAnnotations } = require("./computer-annotations.cjs");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { setImmediate: yieldToEvents } = require("node:timers/promises");
// An ES module, shared with the browser tools; Electron's Node loads it with require().
const { untrustedText } = require("./page-content.js");
const { KeyboardRefusal, NAMED_KEYS, comboParts } = require("./computer-x11.cjs");
const { BUTTONS: HELD_BUTTONS, LEASE_SECONDS, RETURN_SECONDS, createHeldRunner, heldInputs, heldRefusal, prepareHeld } = require("./computer-held.cjs");

const MAX_BATCH = 20;
const MAX_DRAG_POINTS = 32;
const MAX_SESSION_MS = 30 * 60 * 1000;
const APPROVAL_TIMEOUT_MS = 2 * 60 * 1000;
// Input stays held this long at most while a spoken correction is turned into a
// queue update, so a lost update can't freeze Rem.
const VOICE_HOLD_MS = 25_000;
// An open worker turn: computer_next waits at most this long for the user's next spoken
// instruction when the queue is empty, and the tool server asks for less with providers
// whose tool calls can't last that long (computer_tools.NEXT_WAIT_SECONDS).
const MAX_NEXT_WAIT_MS = 150_000;
// Every Computer call adds a screenshot or a reply to the provider's conversation, and a
// larger context makes each decision slower. Raticode can't read the provider's context
// size, so after this many calls in one turn computer_next stops waiting and the turn
// ends: the next instruction starts a fresh turn.
const MAX_OPEN_TURN_CALLS = 60;
// computer_act's ifState: the screen's structure changed since the reply it came from.
const STATE_CHANGED = "The screen changed since your last look (a window opened, closed or took focus, or the user corrected you), so nothing was sent. Here is the current state.";
const MAX_CHANGES = 12;
// Release reasons the window may give, for the phrase trace.
const RELEASE_REASONS = new Set(["decided", "no-control-word"]);
// The window answers the bar's microphone button within a few milliseconds. Without an answer
// this long (the window closed or was busy), the bar goes back to what the window last said.
const MUTE_ANSWER_MS = 1500;
// What the renderer's microphone watch (micWatchdog.js) reports for live voice. "away": the
// microphone is gone (unplugged, or switched to another computer through a KVM switch) and
// the window waits for it to come back. Live voice and Rem's work go on meanwhile.
const MIC_PROBLEMS = new Set(["no-sound", "reconnecting", "away"]);
// The most of a heard phrase the bar shows, about two of its lines.
const HEARD_CHARS = 100;

// Said on the phone's card, and aloud there when the user turned that on.
const LOCKED_FOR_PHONE = "Your computer is locked. Rem hears you, but can't use the screen until you unlock it.";
// The bar's words for a microphone that delivers no sound: a short one beside "Mic" and,
// while Rem is idle, a status line and what to do in the hint line under it. The phone's
// card shows the first two.
function micTrouble(mic, source) {
  if (!mic) return null;
  if (mic.problem === "reconnecting") {
    return { short: "Reconnecting", detail: "Reconnecting the microphone…", hint: "It stopped sending sound. Speak again once the bar says Mic on." };
  }
  const name = mic.label.replace(/^default(\s*-\s*|$)/i, "").trim() || "Your microphone";
  if (mic.problem === "away") {
    return { short: "Disconnected", detail: `${name} is disconnected`, hint: "Listening starts again when it reconnects. Rem can still use your computer." };
  }
  if (source === "phone") {
    return { short: "No sound", detail: "No sound from your phone's microphone", hint: "Check the phone and its connection." };
  }
  return { short: "No sound", detail: `${name} is sending no sound`, hint: "Unmute it, or choose another microphone in Settings > Devices." };
}
const NO_QUEUE = "This thread has no live voice instruction queue. Do what the user's message asks.";
const QUEUE_EMPTY = "The instruction queue is empty. Reply to the user in one or two short sentences and end your turn.";
const TAKE_FIRST = "Take an instruction with computer_next before acting. Nothing was sent.";
// computer_next's answer the first time Rem calls an instruction finished right after its
// last action on it failed or was refused.
const TRY_ANOTHER_WAY = "Not marked finished: your last action on this instruction failed or was refused. Don't give up "
  + "yet. Look at the screen, then try another way: smaller steps, other keys or another input, a different route "
  + "such as a door, a path or a menu, or a different window or view. Call computer_next with finished again "
  + "when it is done, or when you are truly stuck and only the user can get past it; then say in result what you "
  + "tried and what the user can do.";
// After the user pauses Rem, its next input waits for the user to give control back. These tell
// Rem what happened; it never asks permission for what the user already asked.
const PAUSED_MESSAGE = "The user paused Rem, so nothing more was sent. Don't ask "
  + "whether to continue what the user asked: your next computer_act waits until they give control "
  + "back with Resume or by saying continue.";
const RESUMED_MESSAGE = "The user gave control back. Nothing was sent; this is the screen now. "
  + "Carry on with the user's request from here without asking.";
const STILL_PAUSED = "The user still has control after two minutes, so nothing was sent. Tell the user "
  + "in one short sentence that you'll carry on when they say continue or press Resume, then end "
  + "your turn. In live voice, don't mark the instruction finished: it stays queued and starts again "
  + "when they give control back.";
// Choices on Rem's question a spoken yes or no picks when the user doesn't say a choice's name.
const YES_CHOICE = /^(?:continue|resume|yes|ok|okay|allow|go ahead|go on|keep going|carry on|proceed)$/i;
const NO_CHOICE = /^(?:no|stop|no, stop|cancel|deny|don't|do not)$/i;
const STOP_DOUBLE_MS = 1000;
// Moving the mouse never pauses Rem: the user pauses it with Pause or by saying "pause".
// How far the user may move the pointer between Rem's move and its press before the press
// is refused, so it can't land where the user moved the pointer to.
const PRESS_SLACK_PX = 6;
// A press refused because the pointer isn't at the exact point Rem checked: the user moved
// it, or the app under it holds the pointer, as games do.
const POINTER_MOVED = "The pointer isn't where Rem moved it: the user moved it, or the app holds the pointer "
  + "as a game does. Nothing was pressed there. Observe the screen again, or use keys or look.";
// Rem couldn't read where the pointer is, so it sent nothing that depends on it.
const POINTER_UNREAD = "Rem couldn't read where the pointer is, so nothing more was sent. Observe the screen again.";
const WATCH_MS = 150;
const WINDOW_EVENT_INTERVAL_MS = 32;
const SCREENSHOT_SETTLE_MS = 150;
const MAX_CAPTURE_RETRIES = 3;
const IMAGE_CHUNK_BYTES = 1024 * 1024;
// Check more often in the last 10 ms of a standalone conditional wait.
const FINAL_FOCUS_LEAD_MS = 10;
const LONG_SIDE = 1280;
// A phrase's times from the window (computerVoice.js sendTrace): numbers only, never words.
function phraseTrace(message) {
  const ms = value => Number.isFinite(value) && value >= 0 ? Math.min(Math.round(value), 3_600_000) : null;
  return {
    phrase: Number.isSafeInteger(message.phrase) ? message.phrase : null,
    speechEnd: ms(message.speechEnd), final: ms(message.final), sent: ms(message.sent), reply: ms(message.reply),
    hold: ["soft", "hard"].includes(message.hold) ? message.hold : "",
    guess: ["match", "changed", "none"].includes(message.guess) ? message.guess : "none",
    guessLead: ms(message.guessLead),
  };
}

const STALE_REGION = "That regionRef is no longer valid. Request a fresh close-up with computer_observe.";
// For a close-up hover or scroll, and the rectangle it uses: X11 also lists the menus and
// tooltips its window manager leaves out (marked unmanaged). macOS and Windows always list them.
const WITH_POPUPS = Object.freeze({ popups: true });
// The same scan for every other read. When the driver can't place a popup it goes on top,
// which can only hide or refuse too much: just the ones Rem may not use are kept.
const GUARD_POPUPS = Object.freeze({ popups: "guard" });
// How often Raticode looks again at what lies under drawings still on the screen.
const DRAWING_WATCH_MS = 1000;
const BATCH_TARGET_CHANGED = "Rem couldn't verify the same focused window and target. Inspect the new view before continuing.";
const MAX_TEXT = 2000;
const MAX_WAIT_SECONDS = 10;
const MAX_WAIT_TITLE = 120;
// A region wait samples its close-up this often between captures.
const REGION_POLL_MS = 40;
const NO_REGION_BASELINE = "The last screenshot Rem received this turn isn't a close-up of this region at this screen size. Request a fresh close-up of the region first.";
// Typed text goes out a line or this many characters at a time, focus checked before each.
const TYPE_PIECE = 64;
// A bare function key can slide in a drop-down terminal (F12 for Yakuake or Guake); the
// next focus check waits this long so it sees the window that took the focus.
const FUNCTION_KEY_SETTLE_MS = 250;
// A key action can press its combination this many times, checking focus before each
// press, or hold it down this long before releasing it.
const MAX_KEY_REPEAT = 50;
const MAX_HOLD_SECONDS = 5;
// A hold with a during list (mouse input while the keys are down) can last longer, and
// runs at most this many looks, clicks and scrolls.
const MAX_HOLD_DURING_SECONDS = 10;
const MAX_DURING = 8;
// Nothing a hold runs can keep its keys down this long past the hold's time.
const HOLD_GRACE_MS = 250;
// A look moves the mouse by relative steps this often, for this long at most, this far
// at most on each axis.
const LOOK_STEP_MS = 16;
const MAX_LOOK_SECONDS = 5;
const DEFAULT_LOOK_SECONDS = 0.5;
const MAX_LOOK_DISTANCE = 4000;
const NO_INPUT_DEVICES = "Raticode couldn't tell the user's mouse and keyboard apart from Rem's input this time, so Rem stopped looking around or using the mouse while holding keys. Nothing more was sent. Don't give up: observe, then send the look again with a smaller dx, or get there another way, such as the game's own turn keys, a or d to step sideways, s to back up, or a hold without during.";
// On KDE Plasma Rem's input comes back through KWin a few ms after the driver's sync. A
// look waits this long for it, and gives a first step that never shows up (KWin can
// drop one while it sets up Rem's input) this many steps in all before it stops.
const ECHO_WAIT_MS = 250;
const LOOK_UNCONFIRMED_STEPS = 2;
// The paired phone's screen preview: the bar says the phone is watching until this long
// after its last frame request, and Stop on the bar refuses previews for a minute.
const PHONE_WATCH_MS = 3000;
const PREVIEW_STOP_MS = 60_000;
const PREVIEW_LONG_SIDE = 640;
const WATCH_LIMIT_MS = 25_000;
// The mouse button a drag holds.
const DRAG_BUTTONS = Object.freeze({ left: 1, middle: 2, right: 3 });
// Presses for each click type.
const CLICK_PRESSES = Object.freeze({ double_click: 2, triple_click: 3, move: 0 });
const LOG_LIMIT_BYTES = 1024 * 1024;

// App names by kind. A window matches by its WM_CLASS names (X11) and by its program:
// the file name of /proc/<pid>/exe and /proc/<pid>/comm for the window's pid, so a
// terminal or editor with an unlisted or renamed class still matches. On X11 the pid is
// the one the X server took from the window's client connection (XRes), which the window
// can't change; its own _NET_WM_PID counts only when the server has none. Matching
// ignores case, and a class name matches whole or without a reverse-domain prefix such
// as org.kde. Any class
// or program starting with "jetbrains-" counts as a code editor.
const DENIED_APPS = Object.freeze({
  terminal: ["konsole", "yakuake", "gnome-terminal", "gnome-terminal-server", "kgx", "console", "ptyxis", "xterm", "uxterm", "rxvt", "urxvt",
    "alacritty", "kitty", "wezterm", "wezterm-gui", "wezterm-mux-server", "foot", "footclient", "tilix", "terminator", "xfce4-terminal",
    "lxterminal", "mate-terminal", "terminology", "ghostty", "warp", "warp-terminal", "tabby", "hyper", "guake", "tilda", "st",
    "cool-retro-term", "qterminal", "blackbox", "blackbox-terminal", "contour", "rio", "deepin-terminal", "kermit", "sakura", "termite",
    "terminal", "iterm2", "windowsterminal", "cmd", "powershell", "pwsh", "conhost", "putty", "pterm", "cosmic-term",
    "com.system76.cosmicterm", "waveterm", "iterm",
    // Windows: Windows Terminal's host, console windows by class, Git Bash and other consoles.
    "openconsole", "wt", "consolewindowclass", "cascadia_hosting_window_class", "mintty", "wsl", "wslhost", "bash",
    "conemu", "cmder", "powershell_ise", "mobaxterm", "ttermpro", "securecrt", "xshell"],
  editor: ["code", "code-oss", "vscodium", "codium", "cursor", "windsurf", "zed", "zeditor", "sublime_text", "android-studio",
    "idea", "pycharm", "webstorm", "clion", "goland", "rider", "rustrover", "phpstorm", "rubymine", "datagrip", "dataspell", "fleet",
    "emacs", "gvim", "neovide", "nvim-qt", "gnvim", "goneovim", "lapce", "helix-gpui", "kate",
    // Python shells and IDEs with a built-in terminal run what Rem types.
    "thonny", "idle", "idle3", "qtcreator", "gnome-builder", "org.gnome.builder", "geany", "spyder", "kdevelop",
    // macOS: Visual Studio Code's bundle ID ends in vscode; Script Editor and Automator run scripts.
    "vscode", "visual studio code", "xcode", "script editor", "scripteditor2", "automator", "bbedit", "textmate", "nova",
    // Windows: Visual Studio and Notepad++, which runs commands from its Run menu.
    "devenv", "notepad++",
    // Other names of the same editors: preview builds, Android Studio on Windows and macOS,
    // and IDLE, which runs in Python's own program on Windows.
    "code-insiders", "code - insiders", "visual studio code - insiders", "vscodeinsiders", "android studio", "com.google.android.studio", "studio", "pythonw",
    "macvim", "vimr", "kiro", "trae", "antigravity", "positron", "rstudio", "windsurf-next", "windsurf - next",
    "vscodium-insiders", "vscodium - insiders", "codium-insiders"],
  // Explorer is also Windows' desktop and taskbar.
  files: ["dolphin", "nautilus", "thunar", "nemo", "pcmanfm", "pcmanfm-qt", "caja", "krusader", "doublecmd", "finder", "explorer",
    "totalcmd", "totalcmd64", "dopus", "everything"],
  passwords: ["keepassxc", "keepass", "keepass2", "1password", "bitwarden", "kwalletmanager5", "kwalletmanager", "seahorse", "enpass", "lastpass",
    "secrets", "proton pass", "proton-pass", "keeper", "keeper password manager", "keeperpasswordmanager", "nordpass", "dashlane", "buttercup",
    "passwords", "keychain access", "keychainaccess", "1password 7", "strongbox"],
  // One-time sign-in codes. Yubico Authenticator's program is also named "authenticator".
  authenticator: ["authenticator", "yubioath", "yubioath-flutter", "yubioath-desktop", "yubico authenticator", "keysmith", "otpclient"],
  // Windows that ask for a passphrase or an admin or wallet password.
  "secret-prompt": ["pinentry", "pinentry-qt", "pinentry-qt5", "pinentry-gtk", "pinentry-gtk-2", "pinentry-gnome3", "ssh-askpass",
    "x11-ssh-askpass", "gnome-ssh-askpass", "ksshaskpass", "lxqt-openssh-askpass", "gcr-prompter", "gcr-ssh-askpass", "gcr4-ssh-askpass",
    "polkit-kde-authentication-agent-1", "polkit-gnome-authentication-agent-1", "lxqt-policykit-agent", "mate-polkit",
    "polkit-mate-authentication-agent-1", "xfce-polkit", "lxpolkit", "hyprpolkitagent", "kwalletd5", "kwalletd6", "ksecretd",
    // X11 screen locks: a window over everything that takes the keyboard.
    "i3lock", "slock", "xsecurelock", "xscreensaver", "xlock",
    // macOS: administrator password and Touch ID prompts.
    "securityagent", "coreautha", "coreauthui", "localauthenticationremoteservice",
    // Windows Hello, credential and administrator (UAC) prompts, and Gpg4win's passphrase prompt.
    "credentialuibroker", "consent", "pinentry-w32", "pinentry-basic"],
  // Clipboard history holds what the user copied: passwords, messages.
  "clipboard-manager": ["copyq", "gpaste", "gpaste-ui", "org.gnome.gpaste.ui", "diodon", "clipit", "parcellite", "cliphist",
    "xfce4-clipman", "xfce4-clipman-history", "maccy", "pastebot", "clipy",
    // Windows' clipboard history (Win+V) lives in TextInputHost.
    "ditto", "textinputhost"],
  wallet: ["electrum", "exodus", "ledger live", "ledger-live-desktop", "sparrow", "monero-wallet-gui", "feather", "bitcoin-qt",
    "trezor suite", "trezor-suite"],
  settings: ["systemsettings", "gnome-control-center", "kcmshell5", "kcmshell6", "xfce4-settings-manager", "system preferences", "system settings",
    // They change what the desktop runs at login or from its menus.
    "dconf-editor", "ca.desrt.dconf-editor", "gnome-session-properties", "alacarte", "menulibre",
    "systempreferences", "control center", "controlcenter",
    // Windows: Task Manager, the Registry Editor, Control Panel, management consoles and
    // what starts at sign-in.
    "taskmgr", "regedit", "regedt32", "mmc", "control", "msconfig", "systempropertiesadvanced", "taskschd"],
  // App launchers, run dialogs and the desktop shell start any program by name.
  launcher: ["krunner", "plasmashell", "gnome-shell", "albert", "ulauncher", "rofi", "dmenu", "wofi", "fuzzel", "tofi", "bemenu",
    "synapse", "kupfer", "cerebro", "launchy", "gmrun", "grun", "xfce4-appfinder", "lxqt-runner", "mate-panel", "xfce4-panel",
    "lxqt-panel", "budgie-panel", "cinnamon", "kickoff", "sway-launcher-desktop", "nwg-drawer", "nwg-menu", "walker", "anyrun",
    "kmenuedit", "spotlight", "alfred", "raycast", "powertoys.powerlauncher", "searchhost", "startmenuexperiencehost",
    // macOS: the Dock opens any app; Shortcuts runs shell scripts.
    "dock", "launchpad", "shortcuts",
    "searchapp", "searchui", "shellexperiencehost", "flow.launcher", "keypirinha", "wox"],
  // A VM or remote desktop shows another computer's terminals and files, which the deny
  // list can't see inside it.
  remote: ["remmina", "virt-manager", "virt-viewer", "remote-viewer", "virtualbox", "virtualboxvm", "virtualbox machine",
    "virtualbox manager", "vmware", "vmplayer", "vmware-vmx", "gnome-boxes", "boxes", "connections", "gnome-connections", "qemu",
    "qemu-system-x86_64", "qemu-system-aarch64", "xfreerdp", "xfreerdp3", "wlfreerdp", "wlfreerdp3", "sdl-freerdp", "sdl-freerdp3",
    "vncviewer", "xvncviewer", "xtightvncviewer", "tigervnc", "krdc", "rustdesk", "anydesk", "teamviewer", "nxplayer", "x2goclient",
    "looking-glass-client", "screen sharing", "screensharing", "microsoft remote desktop", "windows app", "utm",
    "parallels desktop", "vmware fusion",
    // Windows: Remote Desktop, Hyper-V's window and Windows Sandbox.
    "mstsc", "msrdc", "vmconnect", "windowssandbox", "windowssandboxclient", "windowssandboxremotesession"],
  // Windows draws a Store app's window in this host. Named itself, the app inside is unknown.
  unidentified: ["applicationframehost"],
  raticode: ["raticode", "taskurotta", "gofer-flow-ui"],
});
const KIND_NAMES = {
  covered: "an overlapping window",
  elevated: "a window running as administrator",
  terminal: "a terminal", editor: "a code editor", files: "a file manager", passwords: "a password manager",
  authenticator: "an authenticator app", "secret-prompt": "a password prompt", "clipboard-manager": "a clipboard manager",
  wallet: "a crypto wallet", settings: "system settings", launcher: "an app launcher", remote: "a VM or remote desktop",
  unidentified: "a Store app Raticode can't identify", raticode: "Raticode",
};
// /proc/<pid>/comm keeps only the first 15 bytes of a program's name.
const COMM_LENGTH = 15;
// Stated intents that need the user's OK: sending, deleting, paying, sign-in secrets.
const RISKY = /\b(send|sends|sending|submit|post|publish|reply all|delete|deletes|deleting|remove|erase|trash|wipe|uninstall|format|pay|payment|purchase|buy|checkout|check out|place order|order now|transfer|wire|donate|subscribe|password|passcode|2fa|sign out|log out)\b/i;
const SYSTEM_MODIFIERS = new Set(["super", "meta", "cmd", "win", "hyper"]);
const FUNCTION_KEY = /^f([1-9]|1[0-9]|2[0-4])$/;
const SUBMIT_KEYS = new Set(["enter", "return", "kp_enter", "linefeed"]);
// Terminals, including ones inside a web page, read ctrl+m as Enter and ctrl+j as a new line.
const CTRL_SUBMIT_KEYS = new Set(["m", "j"]);
const CTRL_KEYS = new Set(["ctrl", "control"]);
// After Rem's ctrl+c or ctrl+x, the app takes the CLIPBOARD once it handles the keys:
// check the owner this often, for up to this long.
const COPY_POLL_MS = 50;
const COPY_SETTLE_MS = 500;
const NEWLINE = /\r\n|\r|\n/;
// Characters an app acts on as a shortcut when they arrive as text: Windows edit boxes paste
// on U+0016, as for ctrl+v. Tabs and line breaks have their own keys and checks.
const CONTROL_CHARACTERS = /[^\P{Cc}\t\r\n]/u;
// computer_ask answers that end the session, as Stop on the bar does.
const STOP_ANSWER = /^(stop|no, stop|cancel)$/i;
// The note under a question Rem directs (askRem): while Rem looks, and when it can't tell.
const CHECKING_NOTE = "Rem is checking what you said…";
const UNSETTLED_NOTE = "Rem couldn't tell from what you said, so this one is yours.";
// Threads Rem started that it still answers for (directByRem).
const DIRECTED_KEPT = 8;
// How long checkTurn waits for the session of a turn the window heard end: the session ends
// once the turn's capabilities do, which can come just after the reply.
const TURN_END_WAIT_MS = 3000;
// How the work on Rem's goal ended, as the backend's /computer/rem-check hears it
// (rem_computer_goals.ENDINGS), when the window, not the turn, ended it.
const GOAL_ENDINGS = {
  stopped: "stopped",       // Stop, Esc, a spoken stop, Rem's stop, the phone or the thread's Stop
  limited: "limited",       // the 30-minute limit of a session without live voice: the goal goes on
  steps: "steps",           // the user's action limit: the goal waits for the user, like a stop
  lost: "lost",             // Raticode closing, the window going away, or live voice ending on its own
  paused: "paused",         // it ended while the user had control, or the user took over its thread
  unanswered: "unanswered", // a question or permission nobody answered
  refused: "refused",       // the user refused a step
};
// Stop reasons that aren't the user's: the goal goes on after them. The action limit
// ("steps") is the user's own cap on a session, so it is never one of them.
const LIMIT_REASONS = new Set(["time"]);
const LOST_REASONS = new Set(["quit", "window", "voice-lost"]);
// Why a stop with [reason] ended the work on Rem's goal.
function stopEnding(reason) {
  if (LIMIT_REASONS.has(reason)) return GOAL_ENDINGS.limited;
  if (reason === "steps") return GOAL_ENDINGS.steps;
  if (LOST_REASONS.has(reason)) return GOAL_ENDINGS.lost;
  if (reason === "unanswered") return GOAL_ENDINGS.unanswered;
  return GOAL_ENDINGS.stopped;
}

// A question's choice named by its place, such as "the second one", "number two" or "the last
// one", or undefined. Only those words: "the second one, but bigger" is no choice.
const ORDINALS = [["first", "one", "1"], ["second", "two", "2"], ["third", "three", "3"], ["fourth", "four", "4"], ["fifth", "five", "5"], ["sixth", "six", "6"]];
function choiceByPlace(said, choices) {
  const [, place, number] = /^(?:the )?(?:(first|second|third|fourth|fifth|sixth|last)(?: (?:one|choice|option))?|(?:number|option|choice) (\w+))$/.exec(said) || [];
  if (place === "last") return choices.at(-1);
  const word = place || number;
  return word ? choices[ORDINALS.findIndex(words => words.includes(word))] : undefined;
}

// Spoken words or a choice's label, compared without case, punctuation or extra spaces.
function plainWords(text) {
  return String(text || "").toLowerCase().replace(/[’]/g, "'").replace(/[^\p{L}\p{N}'\s]+/gu, " ").replace(/\s+/g, " ").trim();
}
// Pointer actions that take a close-up's regionRef. A move there is a hover.
const REGION_ACTIONS = new Set(["click", "double_click", "triple_click", "right_click", "middle_click", "drag", "move", "scroll"]);
const POINTER_ACTIONS = REGION_ACTIONS;
const ACTIONS = new Set([...POINTER_ACTIONS, "look", "type", "key", "wait"]);
// What a key hold's during list may run: relative looks, and clicks and scrolls where the
// pointer already is, so nothing jumps the pointer while the keys are down.
const DURING_ACTIONS = new Set(["look", "click", "right_click", "scroll"]);
const DURING_FIELDS = Object.freeze({
  look: ["type", "dx", "dy", "seconds", "intent"],
  click: ["type", "intent"],
  right_click: ["type", "intent"],
  scroll: ["type", "direction", "amount", "intent"],
});
// Window handles: the short names ("w1", "w2"…) Rem's window lists give each window, so
// two windows of one app with the same title stay apart. A handle belongs to one window
// for the whole session and is never given to another. They name windows; they grant
// nothing, and every check still runs on the window they name.
const WINDOW_HANDLE = /^w[1-9]\d{0,6}$/;
const MAX_HANDLES = 4096;
const UNKNOWN_HANDLE = "That window handle isn't in Rem's window lists. Observe the screen again and use a window from windows or desktopWindows.";
// Where place_window puts a window, as parts of its monitor's work area: x, y, width, height.
const PLACES = Object.freeze({
  left_half: [0, 0, 0.5, 1], right_half: [0.5, 0, 0.5, 1],
  top_half: [0, 0, 1, 0.5], bottom_half: [0, 0.5, 1, 0.5], maximize: [0, 0, 1, 1],
});

// A class name as the deny list matches it: lower case, both whole and without a
// reverse-domain prefix, since some apps' last part alone is too plain to list
// (org.gnome.GPaste.Ui would be just "ui"). "studio" counts only as a whole name: it is
// Android Studio's Windows program, but also the end of OBS's ID, com.obsproject.Studio.
// "control" is Windows' Control Panel.
const WHOLE_NAMES = new Set(["studio", "control"]);
function normalizedApp(name) {
  const lower = String(name || "").trim().toLowerCase();
  if (!lower.includes(".") || lower.includes(" ")) return [lower];
  const last = lower.split(".").pop();
  return WHOLE_NAMES.has(last) ? [lower] : [lower, last];
}

// 64-bit Windows programs often end in 64: idea64, studio64, conemu64.
function deniedNames(name) {
  return name.endsWith("64") ? [name, name.slice(0, -2)] : [name];
}

// A program's name as /proc gives it: the file name, lower case, without the
// " (deleted)" the kernel adds once an update replaced the file.
function programName(name) {
  return path.basename(String(name || "").trim().replace(/ \(deleted\)$/, "")).toLowerCase();
}

// The names of the program behind a process: its executable's file name and its comm.
// Empty when /proc can't say (another platform, the process ended, or not ours to read).
function processNames(pid, { requireExecutable = false } = {}) {
  const id = Number(pid);
  if (!Number.isInteger(id) || id <= 0) return [];
  const names = [];
  try { names.push(fs.readlinkSync(`/proc/${id}/exe`)); }
  catch { if (requireExecutable) return []; }
  try { names.push(fs.readFileSync(`/proc/${id}/comm`, "utf8")); } catch { /* not readable */ }
  return [...new Set(names.map(programName).filter(Boolean))];
}

function listedProgram(apps, name) {
  return apps.includes(name) || (name.length === COMM_LENGTH && apps.some((app) => app.length > COMM_LENGTH && app.startsWith(name)));
}

// The deny-list kind of a window, from its class names and its programs (set by the
// gate from the window's pid), or "" when Rem may use it.
function deniedKind(window) {
  if (!window) return "";
  if (window.protected) return "covered";
  if (window.own) return "raticode";
  // Windows drops Raticode's input into a program running as administrator, and such a
  // program can change the whole computer.
  if (window.elevated) return "elevated";
  const names = [window.app, window.appInstance, String(window.desktopFile || "").replace(/\.desktop$/i, "")].flatMap(normalizedApp).filter(Boolean).flatMap(deniedNames);
  const programs = (Array.isArray(window.programs) ? window.programs : []).map(programName).flatMap(normalizedApp).filter(Boolean).flatMap(deniedNames);
  for (const [kind, apps] of Object.entries(DENIED_APPS)) {
    if (names.some((name) => apps.includes(name)) || programs.some((name) => listedProgram(apps, name))) return kind;
  }
  return [...names, ...programs].some((name) => name.startsWith("jetbrains-")) ? "editor" : "";
}

function appLabel(window) {
  return String(window?.app || window?.appInstance || "an unnamed app").slice(0, 60);
}

function inside(window, x, y) {
  return x >= window.x && y >= window.y && x < window.x + window.width && y < window.y + window.height;
}

// The topmost window under a point; windows are listed bottom first.
function windowAt(windows, x, y) {
  for (let index = windows.length - 1; index >= 0; index -= 1) {
    if (inside(windows[index], x, y)) return windows[index];
  }
  return null;
}

// The parts of the listed windows that match and that no other window covers, as
// rectangles that don't overlap.
function visibleAreas(windows, matches) {
  const chosen = new Set(windows.filter(matches));
  if (!chosen.size) return [];
  const edges = (from, size) => [...new Set(windows.flatMap((window) => [window[from], window[from] + window[size]]))].sort((a, b) => a - b);
  const xs = edges("x", "width");
  const ys = edges("y", "height");
  const areas = [];
  for (let row = 1; row < ys.length; row += 1) {
    let open = null;
    for (let column = 1; column < xs.length; column += 1) {
      if (!chosen.has(windowAt(windows, xs[column - 1], ys[row - 1]))) { open = null; continue; }
      if (open) open.width = xs[column] - open.x;
      else areas.push(open = { x: xs[column - 1], y: ys[row - 1], width: xs[column] - xs[column - 1], height: ys[row] - ys[row - 1] });
    }
  }
  return areas;
}

// Whether a password prompt, a screen lock or KDE's own permission prompt is on the screen,
// in X11's list or KDE's. One that keeps itself out of screenshots (hidden) counts too.
const PROMPT_OPEN = "A password or permission prompt is open, so nothing was drawn. Let the user answer it first.";
function promptOpen(...lists) {
  return lists.some((windows) => windows?.some((window) => !window.minimized
    && (window.prompt || deniedKind(window) === "secret-prompt")));
}

function pointerTargets(action, windows) {
  const targets = [windowAt(windows, action.x, action.y)];
  if (action.type === "drag") targets.push(windowAt(windows, action.toX, action.toY));
  return targets;
}

function sameWindow(target, original) {
  return target?.id === original?.id && target?.pid === original?.pid
    && target?.app === original?.app && target?.appInstance === original?.appInstance;
}

// What a window handle stands for: KWin names a window by a UUID in braces, X11 by a
// number, and the process and class must match too, so a reused X11 id is a new window.
// A cover, a protected area above a KDE app, has none.
function windowKey(window) {
  if (!window || window.id == null || window.protected) return "";
  return `${typeof window.id === "string" ? "kde" : "x11"}:${window.id}:${window.pid ?? ""}:${window.app ?? ""}`;
}

function windowIdentity({ id, pid, app, appInstance }) {
  return { id, pid, app, appInstance };
}

function windowSnapshot(window) {
  const { x, y, width, height } = window;
  return { ...windowIdentity(window), x, y, width, height };
}

// What a pointer action is called in a skip message.
function pointerName(type) {
  return { move: "hover", scroll: "scroll", drag: "drag" }[type] || "click";
}

function sameBounds(a, b) {
  return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
}

function dragMoves(action) {
  return [...(action.path ?? []), { x: action.toX, y: action.toY }];
}

// Clip the segment to the window's pixel edges. Even a one-pixel obstruction
// between two requested points can split a stroke across windows.
function crossesWindow(from, to, window) {
  let start = 0;
  let end = 1;
  for (const axis of ["x", "y"]) {
    const low = window[axis] - 0.5;
    const high = low + (axis === "x" ? window.width : window.height);
    const delta = to[axis] - from[axis];
    if (!delta) {
      if (from[axis] < low || from[axis] > high) return false;
      continue;
    }
    const a = (low - from[axis]) / delta;
    const b = (high - from[axis]) / delta;
    start = Math.max(start, Math.min(a, b));
    end = Math.min(end, Math.max(a, b));
    if (start > end) return false;
  }
  return true;
}

function dragPathRefusal(action, windows, original) {
  const target = windowAt(windows, action.x, action.y);
  const blocked = "The entire drag path must stay in one unobstructed window.";
  const kind = deniedKind(target);
  if (kind) return refusedApp(kind);
  if (!target || !sameWindow(target, original)) return blocked;
  const above = windows.slice(windows.indexOf(target) + 1);
  let from = action;
  for (const to of dragMoves(action)) {
    const next = windowAt(windows, to.x, to.y);
    const cover = next === target ? above.find((window) => crossesWindow(from, to, window)) : next;
    if (next !== target || cover) {
      const restriction = deniedKind(cover);
      return restriction ? refusedApp(restriction) : blocked;
    }
    from = to;
  }
  return "";
}

function pointerRefusal(action, approved, windows, { afterApproval = false } = {}) {
  if (action.path) {
    const reason = dragPathRefusal(action, windows, approved[0]);
    if (!afterApproval || !reason) return reason;
    return `The drag path changed while Rem waited for approval. Rem skipped this action and the rest of the batch. ${reason}`;
  }
  const targets = pointerTargets(action, windows);
  for (const [index, target] of targets.entries()) {
    const original = approved[index];
    const kind = deniedKind(target);
    // A desktop point has no window. A new window of the same app also counts
    // as a change, even if the old window still has keyboard focus.
    if (!kind && sameWindow(target, original)) continue;
    const point = action.type === "drag" ? (index === 0 ? "drag start" : "drag destination") : `${pointerName(action.type)} target`;
    const when = afterApproval ? " while Rem waited for approval" : "";
    return `The ${point} changed${when}. Rem skipped this action and the rest of the batch.${kind ? ` ${refusedApp(kind)}` : ""}`;
  }
  return "";
}

// A key combination the desktop, not the focused app, answers: launchers (super,
// alt+F1, alt+F2, alt+space, ctrl+esc), terminals and session keys (ctrl+alt+…) and
// screenshots. Returns the combination when refused, or "". It reads key names as the
// driver's parseCombo does, aliases included (control is ctrl, win is super), so it
// judges the keys the driver would press.
function desktopShortcut(keys) {
  const parts = comboParts(keys).map((part) => part.toLowerCase());
  const symbols = new Set(parts.map((part) => NAMED_KEYS[part]).filter(Boolean));
  const has = (name) => parts.includes(name) || (NAMED_KEYS[name] !== undefined && symbols.has(NAMED_KEYS[name]));
  const alt = has("alt") || has("altgr") || has("option");
  const ctrl = has("ctrl") || has("control");
  const refused = parts.some((part) => SYSTEM_MODIFIERS.has(part)) || symbols.has(NAMED_KEYS.super)
    || (ctrl && alt)
    || (alt && (parts.some((part) => FUNCTION_KEY.test(part)) || has("space")))
    || (ctrl && (has("esc") || has("escape")))
    || has("printscreen") || has("print") || has("sysrq");
  return refused ? parts.join("+") : "";
}

// macOS shortcuts the system answers rather than the app: Spotlight and input sources
// (cmd+space, ctrl+space), the app switcher (cmd+tab, cmd+`), Force Quit (cmd+option+esc),
// lock and log out (ctrl+cmd+q, cmd+shift+q), screenshots (cmd+shift+3 to 6), Mission
// Control and Spaces (ctrl+arrows), the Dock (cmd+option+d, ctrl+f3), the menu bar (ctrl+f2),
// VoiceOver (cmd+f5) and Zoom (cmd+option+8). Returns the combination when refused, or "".
function macDesktopShortcut(keys) {
  const parts = comboParts(keys).map((part) => part.toLowerCase());
  const has = (...names) => names.some((name) => parts.includes(name));
  const cmd = has("cmd", "command", "super", "meta", "win");
  const ctrl = has("ctrl", "control");
  const alt = has("alt", "option", "opt");
  const refused = (cmd && has("space", "tab", "`", "f5"))
    || (ctrl && has("space", "left", "right", "up", "down", "arrowleft", "arrowright", "arrowup", "arrowdown", "f2", "f3"))
    || (cmd && alt && has("esc", "escape", "d", "8"))
    || (cmd && has("q") && (ctrl || has("shift")))
    || (cmd && has("shift") && has("3", "4", "5", "6", "#", "$", "%", "^"))
    || has("printscreen", "print", "sysrq");
  return refused ? parts.join("+") : "";
}

// On macOS cmd does what ctrl does on Linux (cmd+v pastes, cmd+c copies, cmd+option+i opens
// developer tools), so the checks read cmd as ctrl and option as alt. The key Rem asked for
// is still the one pressed.
const MAC_POLICY_KEYS = { cmd: "ctrl", command: "ctrl", super: "ctrl", meta: "ctrl", win: "ctrl", control: "ctrl", option: "alt", opt: "alt" };
function policyAction(action, driverKind) {
  if (driverKind !== "macos" || action?.type !== "key") return action;
  const keys = [...new Set(comboParts(action.keys).map((part) => MAC_POLICY_KEYS[part.toLowerCase()] ?? part))];
  return { ...action, keys: keys.join("+") };
}

// What Rem needs to know on a Mac, with every observation.
const MAC_NOTE = "This is macOS: shortcuts use cmd where Linux uses ctrl (cmd+c, cmd+v, cmd+t, cmd+l, cmd+w, cmd+z), "
  + "and option is alt. App menus are in the menu bar at the top of the screen. Look, held controls and a during list "
  + "with mouse input aren't available here.";

// What Rem needs to know on Windows, with every observation: Explorer runs the taskbar, the
// Start menu and the desktop as well as File Explorer, and Rem may not use it.
const WINDOWS_NOTE = "This is Windows: the taskbar, the Start menu and desktop icons belong to Explorer, which RT Computer Use doesn't control. "
  + "Open an installed app with open_app by its name. Windows running as administrator are hidden and refuse input.";

// What confirms Rem's input for each driver kind, in messages to Rem; X11 for the rest.
const INPUT_SYSTEM = Object.freeze({ windows: "Windows", macos: "macOS", wayland: "KDE" });

function refusedApp(kind) {
  return `RT Computer Use doesn't control ${KIND_NAMES[kind]}. Use the enabled file or command tools for ordinary work. Respect protected windows.`;
}

// Keys go to the focused window; with no window manager X11 sends them to the window
// under the pointer. macOS and Windows never do: with no focused window in the list,
// the keyboard belongs to something Raticode can't see, such as the desktop.
const FOCUS_ONLY = new Set(["macos", "windows"]);
function keyTarget(windows, pointer, driverKind) {
  return grabbingPopup(windows) || windows.find((window) => window.focused) || (pointer && !FOCUS_ONLY.has(driverKind) ? windowAt(windows, pointer.x, pointer.y) : null);
}

// macOS keeps an app frontmost while a launcher or a terminal's drop-down window above it
// has the keyboard. Their menu bar icons are always there, and are smaller than this.
const KEYBOARD_COVERS = new Set(["launcher", "terminal", "passwords", "secret-prompt"]);
const COVER_SIZE = Object.freeze({ width: 200, height: 100 });
// On X11 a launcher such as rofi or a screen lock is a popup the window manager doesn't
// list. It grabs the keyboard while the app below still counts as the active one. Panels'
// and shells' own popups, such as tooltips and notifications, don't.
const DESKTOP_SHELLS = new Set(["plasmashell", "gnome-shell", "mate-panel", "xfce4-panel", "lxqt-panel", "budgie-panel", "cinnamon"]);
function grabbingPopup(windows) {
  return windows.findLast((window) => window.unmanaged && KEYBOARD_COVERS.has(deniedKind(window))
    && ![window.app, window.appInstance, ...(window.programs ?? [])].some((name) => DESKTOP_SHELLS.has(String(name || "").toLowerCase())));
}
function keyboardCover(windows) {
  return windows.find((window) => window.popup && window.width > COVER_SIZE.width && window.height > COVER_SIZE.height
    && !window.transparent && KEYBOARD_COVERS.has(deniedKind(window)) && !/^dock$/i.test(window.app));
}

// Input for something the window list doesn't show, on a system where that can't be an
// app Rem may use, or "".
function unseenTargetRefusal(driverKind, action, windows, touched) {
  if (!FOCUS_ONLY.has(driverKind)) return "";
  if (action.type === "key" || action.type === "type") {
    if (touched.some((window) => !window)) return "No window Raticode can see has the keyboard, so nothing was sent. Click in the app's window first, then try again.";
    const cover = driverKind === "macos" && keyboardCover(windows);
    return cover ? `${appLabel(cover)} is open above the app and may have the keyboard, so nothing was sent. ${refusedApp(deniedKind(cover))}` : "";
  }
  // Finder's desktop: a double click opens any file there, scripts included.
  if (driverKind === "macos" && !["move", "scroll", "look"].includes(action.type) && touched.some((window) => !window)) return refusedApp("files");
  return "";
}

// A look, or mouse input while holding keys, needs the pointer over the focused window
// that gets the keys, such as a game. Returns why not, or "".
function heldPointerRefusal(windows, point, target) {
  const focused = permittedFocus(windows);
  const under = point ? windowAt(windows, point.x, point.y) : null;
  if (focused && sameWindow(focused, target) && sameWindow(under, focused)) return "";
  return "Rem looks around, and clicks or scrolls while holding keys, only with the pointer over the focused window, such as a game. Click in that window or move the pointer over it first, then try again.";
}

// Enter submits forms, sends messages and runs commands whatever the stated intent, so
// a key combination with Enter in it (ctrl+Enter, shift+Return, KP_Enter…), ctrl+m or
// ctrl+j, or typed text with a newline needs its own OK.
function pressesEnter(action) {
  if (action.type === "key") {
    if (comboParts(action.keys).some((part) => SUBMIT_KEYS.has(part.toLowerCase()))) return true;
    return comboReadings(action.keys).some(({ modifiers, key }) => CTRL_SUBMIT_KEYS.has(key)
      && [...modifiers].some((name) => CTRL_KEYS.has(name)));
  }
  if (action.type === "type") return NEWLINE.test(String(action.text ?? ""));
  return false;
}

// The key names of a combination, lower case, split into its modifiers and last key.
function comboKeys(keys) {
  const parts = comboParts(keys).map((part) => part.toLowerCase());
  return { modifiers: new Set(parts.slice(0, -1)), key: parts.at(-1) ?? "" };
}

// Every combination an app may act on while these keys go down. Modifiers then one key, as
// in ctrl+shift+v, is just that one. Anything else, such as ctrl+v+a or ctrl+v+shift, goes
// down key by key, so the app has already pasted when the last key arrives: each other key
// is read with each subset of the modifiers.
const COMBO_MODIFIERS = new Set(["ctrl", "control", "shift", "alt", "altgr", "option", ...SYSTEM_MODIFIERS]);
function comboReadings(keys) {
  const parts = comboParts(keys).map((part) => part.toLowerCase()).map((part) => (part === "del" ? "delete" : part));
  const others = [...new Set(parts.filter((part) => !COMBO_MODIFIERS.has(part)))];
  if (parts.length < 2 || (others.length === 1 && others[0] === parts.at(-1))) return [comboKeys(parts.join("+"))];
  const subsets = [[]];
  for (const name of new Set(parts.filter((part) => COMBO_MODIFIERS.has(part)))) {
    for (const subset of [...subsets]) subsets.push([...subset, name]);
  }
  return others.flatMap((key) => subsets.map((subset) => ({ modifiers: new Set(subset), key })));
}

// What an action pastes: "clipboard" for ctrl+v, ctrl+shift+v and shift+insert (also
// with ctrl, as xterm reads it), "primary" for a middle click or a middle-button drag
// (X11 pastes the PRIMARY selection where the middle button goes down), or "".
function pasteKind(action) {
  if (action.type === "middle_click" || (action.type === "drag" && action.button === "middle")) return "primary";
  if (action.type !== "key") return "";
  const pastes = comboReadings(action.keys).some(({ modifiers, key }) => (key === "insert" && modifiers.has("shift"))
    || (key === "v" && [...modifiers].some((name) => CTRL_KEYS.has(name))));
  return pastes ? "clipboard" : "";
}

// ctrl+c or ctrl+x on its own: Rem's copy or cut, after which a paste of that
// clipboard needs no OK while its owner stays the same.
function copiesToClipboard(action) {
  if (action.type !== "key") return false;
  const { modifiers, key } = comboKeys(action.keys);
  return (key === "c" || key === "x") && modifiers.size === 1 && CTRL_KEYS.has([...modifiers][0]);
}

// Typed text in the pieces it goes out in: each newline on its own, and the lines
// between cut to at most TYPE_PIECE characters.
function typePieces(text) {
  const pieces = [];
  for (const part of String(text).split(/(\r\n|\r|\n)/)) {
    if (!part) continue;
    if (NEWLINE.test(part)) { pieces.push(part); continue; }
    const characters = [...part];
    for (let index = 0; index < characters.length; index += TYPE_PIECE) pieces.push(characters.slice(index, index + TYPE_PIECE).join(""));
  }
  return pieces;
}

// A function key pressed on its own, such as F12.
function bareFunctionKey(keys) {
  const parts = comboParts(keys);
  return parts.length === 1 && FUNCTION_KEY.test(parts[0].toLowerCase());
}

// Browsers whose address bar opens browser-internal pages: Firefox and its forks, and
// Chromium-based browsers.
const BROWSER_APPS = ["firefox", "firefox-esr", "firefox-bin", "firefox-developer-edition", "firefox-nightly", "librewolf",
  "waterfox", "floorp", "zen", "zen-browser", "zen-alpha", "mullvadbrowser", "tor browser", "torbrowser", "navigator",
  "chromium", "chromium-browser", "chrome", "google-chrome", "google-chrome-stable", "google-chrome-beta", "google-chrome-unstable",
  "brave", "brave-browser", "microsoft-edge", "microsoft-edge-stable", "msedge", "vivaldi", "vivaldi-stable", "vivaldi-bin",
  "opera", "thorium", "thorium-browser", "ungoogled-chromium", "yandex-browser", "epiphany", "falkon", "qutebrowser",
  // macOS: app names, executables and bundle IDs. Windows lists programs, such as msedge, above.
  "safari", "com.apple.safari", "google chrome", "google chrome beta", "google chrome dev", "google chrome canary",
  "com.google.chrome.beta", "com.google.chrome.dev", "com.google.chrome.canary", "brave browser", "com.brave.browser",
  "microsoft edge", "microsoft edge beta", "microsoft edge dev", "microsoft edge canary", "com.microsoft.edgemac",
  "firefox developer edition", "firefox nightly", "mullvad browser", "arc", "company.thebrowser.browser", "orion",
  "com.kagi.kagimacos", "duckduckgo", "com.duckduckgo.macos.browser"];
// An address that opens a browser-internal page or runs script: file: shows local files
// such as SSH keys, about:logins and chrome://password-manager show saved passwords,
// about:config with the browser console runs privileged script, and javascript: and
// data: run script on the page. Matched at the start of any typed line, past spaces and
// invisible format characters; a scheme followed by a space is ordinary text. Browsers
// also correct slips: Firefox reads ile: and le: as file:, and Chromium reads ";" as ":".
const INTERNAL_ADDRESS = /^[\s\p{Cf}]*(?:file|ile|le|about|chrome|resource|view-source|javascript|vbscript|data|blob|jar|moz-extension|chrome-extension|chrome-untrusted|devtools|edge|brave|vivaldi|opera)(?:[:;](?=\S)|\/\/)/imu;
// Developer tools, the browser console and page source: F12, ctrl+shift+i/j/k/c/e/z,
// shift+F7 (Firefox's style editor) and ctrl+u.
const DEVTOOLS_LETTERS = new Set(["i", "j", "k", "c", "e", "z"]);

function browserWindow(window) {
  if (!window) return false;
  const names = [window.app, window.appInstance, String(window.desktopFile || "").replace(/\.desktop$/i, "")].flatMap(normalizedApp).filter(Boolean);
  const programs = (Array.isArray(window.programs) ? window.programs : []).map(programName).flatMap(normalizedApp).filter(Boolean);
  return names.some((name) => name !== "navigator" && BROWSER_APPS.includes(name))
    || (window.appInstance === "Navigator" && firefoxClass(window))
    || programs.some((name) => listedProgram(BROWSER_APPS, name));
}

function devtoolsKey(keys) {
  return comboReadings(keys).some(({ modifiers, key }) => {
    const ctrl = [...modifiers].some((name) => CTRL_KEYS.has(name));
    if (key === "f12") return true;
    if (key === "f7" && modifiers.has("shift")) return true;
    if (ctrl && modifiers.has("shift") && DEVTOOLS_LETTERS.has(key)) return true;
    return key === "u" && ctrl && modifiers.size === 1;
  });
}

// A local document the user can ask to see in their browser, such as a report Rem saved:
// a file: address alone, with the full path to one file whose type a browser shows as a
// page, a picture or text. The same paths a Save or Open dialog takes (fileDialogRefusal):
// never through a hidden file or folder (.ssh, .config, Raticode's data in .local/state),
// "." or "..", a variable such as $HOME, or "~". Never a folder, whose listing links to
// every file in it, and never a file type that holds keys or settings, such as .pem or .conf.
const LOCAL_DOCUMENT_TYPES = new Set(["html", "htm", "xhtml", "pdf", "txt", "md", "svg", "png", "jpg", "jpeg", "gif", "webp", "avif"]);
const LOCAL_DOCUMENT_ADDRESS = /^file:\/\/(?:localhost)?(\/[^\s?#]+)(#[^\s]*)?$/iu;
// A path whose parts are all plain (no hidden part, ".", ".." or empty part) and whose
// file type a browser shows as a document.
function plainDocumentPath(parts) {
  if (!parts.length || parts.some((segment) => !segment.trim() || segment.trim().startsWith("."))) return false;
  const name = parts.at(-1);
  const dot = name.lastIndexOf(".");
  return dot > 0 && LOCAL_DOCUMENT_TYPES.has(name.slice(dot + 1).toLowerCase());
}

// The typed path checked on disk: it must be a regular file, and where links lead must pass
// the same rules, so notes.txt in a cloned repo can't be a link to ~/.ssh/id_ed25519.
function localDocumentOnDisk(typedPath) {
  const target = process.platform === "win32" && /^\/[A-Za-z]:\//.test(typedPath) ? typedPath.slice(1) : typedPath;
  let real;
  try {
    real = fs.realpathSync.native(target);
    if (!fs.statSync(real).isFile()) return false;
  } catch {
    return false;
  }
  const parts = real.replace(/\\/g, "/").split("/").filter((part, index) => index > 0 || !/^[A-Za-z]:$/.test(part)).filter(Boolean);
  return plainDocumentPath(parts);
}

// A browser opens a path typed on its own as a file: address: /home/me/.ssh, ~/Documents,
// ~name, C:\Users\me, C:, C|\ or \\server\share. Text that only looks like one, such as /help in a chat,
// names no folder at the top of this computer's disk.
function startsWithLocalPath(text) {
  const line = String(text ?? "").replace(/\p{Cf}/gu, "").trimStart().split(/[\r\n]/u, 1)[0];
  if (/^(?:~(?:[a-z_][\w.-]*)?(?:[\\/]|\s*$)|[a-z][:|](?:[\\/]|\s*$)|\\\\[^\\\s])/iu.test(line)) return true;
  const top = /^\/+([^/\\?#]+)/u.exec(line)?.[1].trimEnd();
  if (!top || top === "." || top === "..") return Boolean(top);
  let name = top;
  try { name = decodeURIComponent(top); } catch { /* Not percent-encoded. */ }
  return [top, name, name.split(/\s/u, 1)[0]].some((folder) => folder && fs.existsSync(`/${folder}`));
}

function localDocumentPath(text) {
  const typed = String(text ?? "").trim();
  return typed.startsWith("/") && !/[\p{Cc}\p{Cf}\\$~?#%]/u.test(typed) && plainDocumentPath(typed.slice(1).split("/")) && localDocumentOnDisk(typed);
}

function localDocumentAddress(text) {
  const typed = String(text ?? "").trim();
  if (/[\p{Cc}\p{Cf}]/u.test(typed)) return false;
  const match = LOCAL_DOCUMENT_ADDRESS.exec(typed);
  if (!match) return false;
  let path;
  try {
    path = decodeURIComponent(match[1]);
  } catch {
    return false;
  }
  if (/[\p{Cc}\p{Cf}\\$~?#]/u.test(path)) return false;
  return plainDocumentPath(path.slice(1).split("/")) && localDocumentOnDisk(path);
}

// A refusal for a key or text a browser would turn into a browser-internal page, its
// developer tools or script, whatever mode the session is in.
function browserRefusal(action) {
  if (action.type === "type" && INTERNAL_ADDRESS.test(String(action.text ?? "")) && !localDocumentAddress(action.text)) {
    return "RT Computer Use doesn't type browser-internal addresses (about:, chrome:, view-source:, javascript:, data: and the like) into a browser: they show saved passwords or run script. A file: address may only name one local document by its full path, such as file:///home/me/Reports/audit.html: a web page, PDF, text or picture file (.html, .htm, .pdf, .txt, .md, .svg, .png, .jpg and the like), never a folder or a hidden file or folder such as .ssh or .config. Use the enabled file tools for other files, or ask the user.";
  }
  if (action.type === "key" && devtoolsKey(action.keys)) {
    return "RT Computer Use doesn't open a browser's developer tools, console or page source: they run script with the browser's own rights. Ask the user to do it.";
  }
  return "";
}

// A refusal for text a browser's address bar would open as a local file or folder.
function localPathRefusal(action) {
  if (action.type !== "type" || !startsWithLocalPath(action.text) || localDocumentPath(action.text)) return "";
  return "RT Computer Use doesn't type a local file or folder's path into a browser: the address bar opens it as a file: address. It may only name one local document by its full path, such as /home/me/Reports/audit.html, never a folder or a hidden file or folder such as .ssh. Use the enabled file tools for other files, or start the text with another word.";
}

// Each key combination held controls could have down at once, taken alone: a modifier
// subset (ctrl, alt, shift) with each other key. The gate sees every held key as one
// combination, which reads only the last key as "the key", so one extra key hid a refused
// combination such as ctrl+shift+i or ctrl+v.
const HELD_COMBO_MODIFIERS = ["ctrl", "alt", "shift"];
function heldCombos(keys) {
  const modifiers = HELD_COMBO_MODIFIERS.filter((name) => keys.includes(name));
  const others = keys.filter((name) => !HELD_COMBO_MODIFIERS.includes(name));
  const subsets = [[]];
  for (const name of modifiers) for (const subset of [...subsets]) subsets.push([...subset, name]);
  return others.flatMap((key) => subsets.map((subset) => [...subset, key].join("+")));
}

// Why held controls may not have [keys] down together in [target], or "". Paste and Enter
// combinations ask the user on the plain key path, and a key held there would go down
// again and again under one OK, so held controls refuse them outright.
function heldComboRefusal(keys, target, dialog) {
  for (const combo of heldCombos(keys)) {
    const action = { type: "key", keys: combo };
    const shortcut = desktopShortcut(combo);
    if (shortcut) return `Held controls don't press desktop-wide shortcuts such as ${shortcut}. Use open_app for an installed app.`;
    if (pasteKind(action)) return `Held controls don't press ${combo}: it pastes what the user copied. Use a key action, which asks the user first.`;
    if (pressesEnter(action)) return `Held controls don't press ${combo}: apps read it as Enter. Use a key action, which asks the user first.`;
    const refusal = (browserWindow(target) && browserRefusal(action)) || ((dialog || target?.dialog) && fileDialogRefusal(action));
    if (refusal) return refusal;
  }
  return "";
}

// A Save or Open dialog writes or reads whatever path it is given. In a dialog Rem
// never sends text or a key that starts a hidden file or folder (".ssh", ".bashrc",
// ".config/autostart", Raticode's data in ".local/state"), never a path through a
// variable such as $HOME or $XDG_CONFIG_HOME, and never shows hidden files, whatever mode
// the session is in. A dot that ends a piece of text or comes from the "." key alone
// counts too, since the next piece could finish ".ssh". A line break in typed text is
// refused there as well: the driver presses Return for it, which could open a folder and
// start the next piece there. This checks each piece alone and joined to what Rem typed just
// before it (typedBefore), not the finished name: editing keys can still rearrange what is
// in the field.
const HIDDEN_SEGMENT = /^\.(?!\.?$)/u;
// Hidden on Windows and macOS without a dot. What runs at sign-in and saved keys are there.
// Old names Windows still follows into AppData and ProgramData count too, and so do short
// names such as PROGRA~3.
const HIDDEN_FOLDERS = new Set(["appdata", "programdata", "launchagents", "launchdaemons", "keychains",
  "start menu", "application data", "local settings", "all users"]);
const SHORT_NAME = /^\S{1,8}~\d{1,3}(?:\.\S{0,3})?$/u;
// Windows expands %APPDATA%, and shell:startup or ::{…} names a special folder.
const WINDOWS_PATH_NAME = /%[^%\s\\/]+%|^\s*(?:shell:|::\{)/iu;
const DOT_KEYS = new Set([".", ">", "period", "decimal", "kp_decimal", "kp_period", "keypad_decimal"]);
// Keys that type the start of a variable's name: $ and %, also as Shift+4 and Shift+5.
const VARIABLE_KEYS = new Set(["$", "%", "dollar", "percent"]);
function fileDialogRefusal(action) {
  const refused = "In a Save or Open dialog, RT Computer Use doesn't type hidden files or folders (such as .ssh, .bashrc, .config or AppData) or a dot that could start one, paths through variables such as $HOME or %APPDATA%, or browser-internal addresses, and doesn't show hidden files: saving there can change what runs at login, and opening them can share keys. Ask the user to choose that location themselves.";
  if (action.type === "type") {
    // Dialogs drop the quotes around a name, and Windows drops dots and spaces at its end.
    const text = String(action.text ?? "").replace(/[\p{Cf}"]/gu, "");
    if (text.includes("$") || WINDOWS_PATH_NAME.test(text) || /[\r\n\u2028\u2029]/u.test(text) || INTERNAL_ADDRESS.test(text)) return refused;
    const segments = text.replace(/^\s*[a-z]:/iu, "").split(/[\\/]/u).map((segment) => segment.trim());
    if (segments.some((segment) => HIDDEN_SEGMENT.test(segment) || SHORT_NAME.test(segment)
      || HIDDEN_FOLDERS.has(segment.toLowerCase().replace(/[. ]+$/u, "")))) return refused;
    // A lone "." at the end, as in "." or "Downloads/.", is the start of a hidden name
    // when the next piece of text follows it. ".." stays allowed: it goes up a folder.
    if (segments.at(-1) === ".") return refused;
    return "";
  }
  if (action.type === "key") {
    for (const { modifiers, key } of comboReadings(action.keys)) {
      if (key === "h" && [...modifiers].some((name) => CTRL_KEYS.has(name))) return refused;
      // The "." key types a dot, with Alt it shows hidden files in KDE's dialog, and on
      // layouts such as French AZERTY Shift+. is the dot: so any dot key is refused here.
      // ">" is that same key with Shift: cmd+shift+. shows hidden files on macOS.
      if (DOT_KEYS.has(key)) return refused;
      if (VARIABLE_KEYS.has(key) || ((key === "4" || key === "5") && modifiers.has("shift"))) return refused;
    }
  }
  return "";
}

// What Rem typed into this window since it last clicked, pressed Enter, Tab or Escape or
// used a shortcut. An address or a hidden folder can arrive in two pieces, such as C: and
// then \Users\me\.ssh, that each look harmless.
const TYPED_RUN = 4096;
function typedBefore(current, target) {
  const run = current.typedRun;
  return run && run.window === (target?.id ?? null) ? run.text : "";
}

function noteTyped(current, target, action, before) {
  if (action.type === "type") {
    const text = `${before}${action.text ?? ""}`.split(/[\r\n]/u).at(-1).slice(0, TYPED_RUN);
    current.typedRun = { window: target?.id ?? null, text };
  } else if (action.type === "key" && (pressesEnter(action) || comboReadings(action.keys).some(({ modifiers, key }) =>
    ["tab", "esc", "escape"].includes(key) || [...modifiers].some((name) => CTRL_KEYS.has(name) || name === "alt")))) {
    current.typedRun = null;
  }
}

function riskyReason(action) {
  // shift+delete deletes files for good.
  if (action.type === "key" && comboReadings(action.keys).some(({ modifiers, key }) => key === "delete"
      && modifiers.size === 1 && modifiers.has("shift"))) {
    return `press ${action.keys}${action.repeat > 1 ? ` ${action.repeat} times` : ""}`;
  }
  const intent = String(action.intent || "");
  return RISKY.test(intent) ? intent : "";
}

function finiteNumber(value, name) {
  const number = Number(value);
  if (!Number.isFinite(number)) throw new Error(`Give ${name} as a number.`);
  return number;
}

// Screen-supplied text the model reads, cut to 300 characters: no control characters,
// no forged screen-content markers.
function screenText(value) {
  return untrustedText(value, "screen-content").slice(0, 300);
}

function clippedMasks(image, rects, { x: originX = 0, y: originY = 0 } = {}) {
  const clipped = [];
  for (const rect of rects) {
    const left = Math.max(0, rect.x - originX);
    const top = Math.max(0, rect.y - originY);
    const right = Math.min(image.width, rect.x + rect.width - originX);
    const bottom = Math.min(image.height, rect.y + rect.height - originY);
    if (left >= right || top >= bottom) continue;
    clipped.push({ left, top, right, bottom });
  }
  return clipped.sort((a, b) => a.left - b.left);
}

function maskRows(clipped) {
  const edges = new Set();
  for (const { top, bottom } of clipped) {
    edges.add(top);
    edges.add(bottom);
  }
  return [...edges].sort((a, b) => a - b);
}

function* maskSpans(clipped, rows = maskRows(clipped)) {
  // Every row between two consecutive window edges has the same coverage.
  // Merge from left to right once per band, keeping gaps between windows clear.
  for (let i = 1; i < rows.length; i++) {
    const top = rows[i - 1];
    const bottom = rows[i];
    let span;
    for (const rect of clipped) {
      if (rect.top > top || rect.bottom <= top) continue;
      if (span && rect.left <= span.right) {
        span.right = Math.max(span.right, rect.right);
      } else {
        if (span) yield span;
        span = { top, bottom, left: rect.left, right: rect.right };
      }
    }
    if (span) yield span;
  }
}

// Compare the same clipped spans used to mask the image. Windows outside
// the close-up and changes in stacking order alone don't require a retry.
function maskChanged(image, origin, before, after) {
  if (before.length === after.length && before.every((rect, i) => sameBounds(rect, after[i]))) return false;
  const first = clippedMasks(image, before, origin);
  const last = clippedMasks(image, after, origin);
  // Use both scans' edges so a nested window splits the same bands in each.
  const rows = maskRows([...first, ...last]);
  const previous = maskSpans(first, rows);
  for (const span of maskSpans(last, rows)) {
    const old = previous.next().value;
    if (!old || span.left !== old.left || span.right !== old.right
        || span.top !== old.top || span.bottom !== old.bottom) return true;
  }
  return !previous.next().done;
}

async function blackOut(image, rects, origin, shouldStop) {
  let bytes = 0;
  let fills = 0;
  for (const { top, bottom, left, right } of maskSpans(clippedMasks(image, rects, origin))) {
    for (let y = top; y < bottom; y++) {
      const row = y * image.width * 4;
      image.data.fill(0x2a, row + left * 4, row + right * 4);
      bytes += (right - left) * 4;
      fills++;
      // Many narrow windows can cost thousands of fills even for a small area.
      if (shouldStop && (bytes >= IMAGE_CHUNK_BYTES || fills >= 1024)) {
        await yieldToEvents();
        if (shouldStop()) return false;
        bytes = 0;
        fills = 0;
      }
    }
  }
  return true;
}

function screenshotSize({ width, height }) {
  const scale = Math.min(1, LONG_SIDE / Math.max(width, height));
  return {
    width: Math.max(1, Math.round(width * scale)),
    height: Math.max(1, Math.round(height * scale)),
    scale,
  };
}

// Check the exact native pixel the driver will use. A fractional full-view
// coordinate can round across a window boundary, even by a tiny amount.
function nativePoint(screen, fullX, fullY) {
  const { scale } = screenshotSize(screen);
  const x = Math.round(finiteNumber(fullX, "x") / scale);
  const y = Math.round(finiteNumber(fullY, "y") / scale);
  if (fullX < 0 || fullY < 0 || x >= screen.width || y >= screen.height) {
    throw new Error("That point is off the screen. Use coordinates from the full view.");
  }
  return { x, y };
}

// A full-view point that may lie outside the view but inside `area`, in native pixels.
function areaPoint(screen, area, fullX, fullY) {
  const { scale } = screenshotSize(screen);
  const x = Math.round(finiteNumber(fullX, "x") / scale);
  const y = Math.round(finiteNumber(fullY, "y") / scale);
  if (x < area.x || y < area.y || x >= area.x + area.width || y >= area.y + area.height) {
    throw new Error("That point is outside the shared monitor. Use coordinates from the full view.");
  }
  return { x, y };
}

function currentRegion({ current, imageKey }, regionRef) {
  if (regionRef === undefined) return null;
  const image = current.lastImages.get(imageKey);
  return image && image.regionRef === regionRef && image.screen === current.screen ? image : null;
}

function requestedPoint(turn, screen, { regionRef, x, y }) {
  if (regionRef === undefined) return nativePoint(screen, x, y);
  const image = currentRegion(turn, regionRef);
  if (!image || image.screen !== screen) throw new Error(STALE_REGION);
  const { rect, width, height } = image;
  if (!Number.isInteger(x) || !Number.isInteger(y) || x < 0 || y < 0 || x >= width || y >= height) {
    throw new Error(`Give whole pixels inside the ${width} × ${height} close-up.`);
  }
  // Use the captured native edges directly. Resizing rounds each image axis separately.
  return {
    x: rect.x + Math.round(x * rect.width / width),
    y: rect.y + Math.round(y * rect.height / height),
  };
}

// A drawing's far corner: it may sit on the image's far edge and is clamped to the
// screen, so a box reaching past the view still ends at its edge.
function drawingCorner(turn, screen, { regionRef, x, y }) {
  if (regionRef === undefined) {
    const { scale } = screenshotSize(screen);
    return {
      x: Math.min(screen.width, Math.round(finiteNumber(x, "x") / scale)),
      y: Math.min(screen.height, Math.round(finiteNumber(y, "y") / scale)),
    };
  }
  const image = currentRegion(turn, regionRef);
  if (!image || image.screen !== screen) throw new Error(STALE_REGION);
  const { rect, width, height } = image;
  if (!Number.isInteger(x) || !Number.isInteger(y) || x > width || y > height) {
    throw new Error(`Keep the drawing inside the ${width} × ${height} close-up, in whole pixels.`);
  }
  return { x: rect.x + Math.round(x * rect.width / width), y: rect.y + Math.round(y * rect.height / height) };
}

// Native pixels per given pixel: the full view's or a close-up's.
function drawingScale(turn, screen, regionRef) {
  if (regionRef === undefined) return 1 / screenshotSize(screen).scale;
  const image = currentRegion(turn, regionRef);
  if (!image || image.screen !== screen) throw new Error(STALE_REGION);
  return image.rect.width / image.width;
}

function teachingPoints(request) {
  if (request.action === "ask") return request.mark === undefined ? [] : [request.mark];
  // The grant holder's name occupies label on the request, so only the
  // original, top-level mark sends its label as note.
  if (request.marks === undefined) return [{ ...request, label: request.note }];
  if (!Array.isArray(request.marks) || request.marks.length !== 2
    || ["x", "y", "shape", "note", "regionRef"].some((key) => request[key] !== undefined)) {
    throw new Error("Give one point or pass marks with exactly two labeled points.");
  }
  return request.marks;
}

function teachingMark(turn, screen, point, paired) {
  // requestedPoint checks close-up coordinates against the exact image bounds.
  if ((point?.regionRef === undefined && (!Number.isFinite(point?.x) || !Number.isFinite(point?.y)))
    || (point.shape !== undefined && !["arrow", "circle"].includes(point.shape))
    || (point.label !== undefined && typeof point.label !== "string")) {
    throw new Error("Give the mark numeric x and y coordinates, an optional circle or arrow shape and an optional text label.");
  }
  const label = screenText(point.label || "").slice(0, 120);
  if (paired && (!label.trim() || Object.keys(point).some((key) => !["x", "y", "label", "shape", "regionRef"].includes(key)))) {
    throw new Error("Each of the two marks needs x, y and a label. Only shape and regionRef are optional.");
  }
  const { x, y } = requestedPoint(turn, screen, point);
  const kind = point.shape === "arrow" ? "arrow" : "circle";
  return { kind, x, y, label, hold: true };
}

function nativeDragPath(turn, screen, action) {
  const { path, x, y, toX, toY, regionRef } = action;
  if (action.type !== "drag" || !Array.isArray(path) || !path.length || path.length > MAX_DRAG_POINTS) {
    throw new Error(`Only a drag can have a path. Give it 1 to ${MAX_DRAG_POINTS} intermediate points.`);
  }
  if (![x, y, toX, toY].every(Number.isFinite)) throw new Error("Give the drag path a numeric start and destination.");
  return Array.from(path, (point) => {
    if (!Number.isFinite(point?.x) || !Number.isFinite(point?.y) || Object.keys(point).length !== 2) {
      throw new Error("Give each drag path point as a pair of numbers named x and y.");
    }
    return requestedPoint(turn, screen, { regionRef, x: point.x, y: point.y });
  });
}

function scrollButton(direction = "down") {
  const button = { up: 4, down: 5, left: 6, right: 7 }[direction];
  if (!Number.isInteger(button)) throw new Error("Scroll up, down, left or right.");
  return button;
}

// A look: dx and dy as whole steps of mouse movement from where the pointer is, over
// seconds. Fills in the defaults.
function prepareLook(action, maxSeconds) {
  for (const axis of ["dx", "dy"]) {
    const value = action[axis] ?? 0;
    if (!Number.isInteger(value) || Math.abs(value) > MAX_LOOK_DISTANCE) {
      throw new Error(`Give a look's dx and dy as whole numbers from -${MAX_LOOK_DISTANCE} to ${MAX_LOOK_DISTANCE}.`);
    }
    action[axis] = value;
  }
  const seconds = action.seconds ?? DEFAULT_LOOK_SECONDS;
  if (typeof seconds !== "number" || !(seconds > 0) || seconds > maxSeconds) {
    throw new Error(`Give a look's seconds as a number above 0 and at most ${maxSeconds}.`);
  }
  action.seconds = seconds;
}

// The relative steps of a look, LOOK_STEP_MS apart, adding up to exactly dx and dy.
function lookSteps({ dx, dy, seconds }) {
  const count = Math.max(1, Math.round(seconds * 1000 / LOOK_STEP_MS));
  const at = (total, index) => Math.round(total * index / count);
  return Array.from({ length: count }, (_, index) => ({
    dx: at(dx, index + 1) - at(dx, index),
    dy: at(dy, index + 1) - at(dy, index),
  }));
}

// One item of a key hold's during list, checked and copied before any key goes down.
function prepareDuring(raw) {
  if (!raw || typeof raw !== "object" || !DURING_ACTIONS.has(raw.type)) {
    throw new Error("While holding keys Rem can only look, click, right_click or scroll.");
  }
  const extra = Object.keys(raw).find((key) => !DURING_FIELDS[raw.type].includes(key));
  if (extra) {
    throw new Error(raw.type === "look" || !["x", "y", "regionRef", "toX", "toY", "path"].includes(extra)
      ? `A ${raw.type} while holding keys doesn't take ${extra}.`
      : "Clicks and scrolls while holding keys go where the pointer already is, so they take no x, y or regionRef. Use look to move the pointer.");
  }
  const item = { ...raw };
  if (item.type === "look") prepareLook(item, MAX_HOLD_DURING_SECONDS);
  if (item.type === "scroll") {
    item.scrollButton = scrollButton(item.direction);
    item.amount = Math.min(Math.max(Math.round(Number(item.amount) || 3), 1), 25);
  }
  return item;
}

// Validate one action at a time, before asking for approval or sending input.
function prepareAction(turn, screen, action) {
  if (action.regionRef !== undefined && !REGION_ACTIONS.has(action.type)) {
    throw new Error("Only clicks, drags, hover moves, scrolls and teaching marks accept regionRef.");
  }
  if (action.path !== undefined) action.path = nativeDragPath(turn, screen, action);
  if (!ACTIONS.has(action.type)) throw new Error(`Unknown action "${action.type}". Use one of: ${[...ACTIONS].join(", ")}.`);
  const mouseWhileHolding = action.type === "look" || action.during !== undefined;
  // A KDE app view's portal has no relative motion, and its locked pointer leaves no
  // way to tell the user's mouse from Rem's yet.
  if (mouseWhileHolding && (typeof turn.driver?.moveBy !== "function" || typeof turn.driver?.watchInput !== "function")) {
    throw new Error("Rem can't look around or use the mouse while holding keys in this view. It works in apps on X11, XWayland and Windows, not in a KDE app view or on macOS.");
  }
  if (action.type === "look") {
    const extra = ["x", "y", "toX", "toY", "button", "direction", "amount", "keys", "text", "until"].find((key) => action[key] !== undefined);
    if (extra) throw new Error(`A look moves the mouse by dx and dy from where it is, so it doesn't take ${extra}.`);
    prepareLook(action, MAX_LOOK_SECONDS);
  }
  if (action.during !== undefined) {
    if (action.type !== "key" || action.holdSeconds === undefined) throw new Error("Only a key action with holdSeconds accepts during.");
    if (!Array.isArray(action.during) || !action.during.length || action.during.length > MAX_DURING) {
      throw new Error(`Give during as a list of 1 to ${MAX_DURING} look, click, right_click or scroll actions.`);
    }
    action.during = action.during.map(prepareDuring);
    const looking = action.during.reduce((total, item) => total + (item.type === "look" ? item.seconds : 0), 0);
    if (typeof action.holdSeconds === "number" && looking > action.holdSeconds) {
      throw new Error("The looks in during take longer than holdSeconds. Hold the keys longer or look for less time.");
    }
  }
  if (POINTER_ACTIONS.has(action.type)) {
    Object.assign(action, requestedPoint(turn, screen, action));
    if (action.type === "drag") {
      // On a KDE app view a straight drag may end outside the window, anywhere on the
      // shared monitor, to move or resize it; the driver checks each step.
      const area = !action.path && action.regionRef === undefined ? turn.driver?.dragArea : null;
      const end = area ? areaPoint(screen, area, action.toX, action.toY)
        : requestedPoint(turn, screen, { regionRef: action.regionRef, x: action.toX, y: action.toY });
      action.toX = end.x;
      action.toY = end.y;
    }
    if (action.type === "scroll") action.scrollButton = scrollButton(action.direction || "down");
  }
  if (action.type === "type") {
    const length = [...String(action.text ?? "")].length;
    if (!length || length > MAX_TEXT) throw new Error(`Type between 1 and ${MAX_TEXT} characters at a time.`);
    if (CONTROL_CHARACTERS.test(String(action.text))) {
      throw new Error("Rem types only visible characters, tabs and line breaks. Use a key action for a shortcut.");
    }
  }
  if (action.button !== undefined) {
    if (action.type !== "drag") throw new Error("Only a drag accepts button. Use right_click or middle_click for a click.");
    if (!Object.hasOwn(DRAG_BUTTONS, action.button)) throw new Error('Drag with button "left", "middle" or "right".');
  }
  if (action.repeat !== undefined || action.holdSeconds !== undefined) {
    if (action.type !== "key") throw new Error("Only a key action accepts repeat or holdSeconds.");
    if (action.repeat !== undefined && action.holdSeconds !== undefined) throw new Error("Use repeat or holdSeconds on a key action, not both.");
    if (action.repeat !== undefined && (!Number.isInteger(action.repeat) || action.repeat < 1 || action.repeat > MAX_KEY_REPEAT)) {
      throw new Error(`Give repeat as a whole number from 1 to ${MAX_KEY_REPEAT}.`);
    }
    const holdCap = action.during === undefined ? MAX_HOLD_SECONDS : MAX_HOLD_DURING_SECONDS;
    if (action.holdSeconds !== undefined
        && (typeof action.holdSeconds !== "number" || !(action.holdSeconds > 0) || action.holdSeconds > holdCap)) {
      throw new Error(`Give holdSeconds as a number above 0 and at most ${holdCap}${action.during === undefined ? ` (${MAX_HOLD_DURING_SECONDS} with during)` : ""}.`);
    }
    // Pressing Esc twice is the user's Stop. A held Esc would switch that off for the hold.
    if (action.holdSeconds !== undefined && comboParts(action.keys).some((part) => /^esc(ape)?$/i.test(part))) {
      throw new Error("Rem doesn't hold Esc: two presses of Esc are how the user stops Rem. Press Esc instead.");
    }
  }
  if (action.type === "wait" && action.until === "title_contains") {
    if (typeof action.title !== "string" || !action.title.trim() || [...action.title].length > MAX_WAIT_TITLE) {
      throw new Error(`Give title as nonblank text of at most ${MAX_WAIT_TITLE} characters.`);
    }
  } else if (action.title !== undefined || action.until === "title_contains") {
    throw new Error('Use title only with a wait action and until="title_contains".');
  } else if (action.type === "wait" && action.until !== undefined && action.until !== "focus_changed") {
    throw new Error('Use until="focus_changed" or until="title_contains", or omit until for a timed wait.');
  }
}

function rejectedAction(done, type, error, typed = null) {
  if (!done && !typed?.sent) throw error;
  const action = `action ${done + 1}${ACTIONS.has(type) ? ` (${type})` : ""}`;
  const progress = typed?.sent
    ? `Rem stopped during ${action} after typing ${typed.sent} of ${typed.total} characters.`
    : `Raticode rejected ${action}.`;
  return `${progress} ${screenText(error.message)} Rem skipped the rest of the batch. Inspect the screen before retrying. Do not repeat completed actions.`;
}

function nativeRegion(screen, view, { region, screenshot }) {
  if (region === undefined) return undefined;
  if (screenshot === false) throw new Error("A region requires a screenshot. Omit region for a text-only observation.");
  const { x, y, width, height } = region ?? {};
  if (![x, y, width, height].every(Number.isSafeInteger) || Object.keys(region).length !== 4
      || x < 0 || y < 0 || width < 1 || height < 1
      || x + width > view.width || y + height > view.height) {
    throw new Error(`Give region as integer x, y, width and height with positive size inside the full ${view.width} × ${view.height} view.`);
  }
  // Map both edges like a click. The rounded last edge includes the last native pixel.
  const left = Math.round(x / view.scale);
  const top = Math.round(y / view.scale);
  const right = x + width;
  const bottom = y + height;
  return {
    x: left, y: top,
    width: (right === view.width ? screen.width : Math.round(right / view.scale)) - left,
    height: (bottom === view.height ? screen.height : Math.round(bottom / view.scale)) - top,
  };
}

function uniqueFocus(windows) {
  const focused = windows.filter((window) => window.focused === true);
  return focused.length === 1 && focused[0].id != null ? focused[0] : null;
}

function permittedFocus(windows) {
  const window = uniqueFocus(windows);
  return deniedKind(window) ? null : window;
}

// Match a browser window, never a title, dialog or a window identified by
// its class alone. With several windows only the user can choose one.
// macOS names the app "Firefox Developer Edition" where X11's class is firefox-developer-edition.
function firefoxClass(window) {
  return normalizedApp(String(window.app || "").replace(/\s+/g, "-"))
    .some(name => /^firefox(?:-esr|-developer-edition|-nightly)?$/.test(name));
}

function firefoxProgram(name) {
  return /^firefox(?:-bin|-esr|-developer-edition|-nightly)?$/.test(name);
}

// A browser window rather than one of Firefox's other windows: on X11 its class instance is
// Navigator. macOS (the app's bundle ID) and Windows (MozillaWindowClass) name every window
// of the app the same way; Firefox draws its menus and dialogs in popups or other classes.
const FIREFOX_INSTANCES = new Set(["Navigator", "MozillaWindowClass", "org.mozilla.firefox", "org.mozilla.firefoxdeveloperedition", "org.mozilla.nightly"]);

function isFirefoxWindow(window) {
  return window && !window.popup && !deniedKind(window) && (FIREFOX_INSTANCES.has(window.appInstance) || window.native)
    && firefoxClass(window) && window.programs.some(firefoxProgram);
}

// Only translate the complete new-tab sequence. Never send a partial batch
// through XTEST when the user asked for an app outside the X11 window list.
function tabDestination(actions) {
  const [tab, address, type, enter, wait] = actions;
  if (actions.length > 5 || tab?.type !== "key" || tab.keys !== "ctrl+t"
    || address?.type !== "key" || address.keys !== "ctrl+l" || type?.type !== "type"
    || enter?.type !== "key" || enter.keys !== "enter"
    || (wait && (wait.type !== "wait" || wait.until === "focus_changed"))) return null;
  if (typeof type.text !== "string" || !/^https:\/\//i.test(type.text) || /[\s\p{Cc}\\]/u.test(type.text)) return null;
  const url = URL.parse(type.text);
  return url && !url.username && !url.password && url.host.length <= 100 ? url : null;
}

function firefoxWindow(windows) {
  const focused = permittedFocus(windows);
  if (isFirefoxWindow(focused)) return focused;
  const matches = windows.filter(isFirefoxWindow);
  return matches.length === 1 ? matches[0] : null;
}

function firefoxFocused(windows, target) {
  const focused = permittedFocus(windows);
  return isFirefoxWindow(focused) && sameWindow(focused, target);
}

// Compare the whole native window. Two positions can clip to the same rectangle.
function sameFocusedWindow(window, original) {
  if (!original || !window) return window === original;
  return sameWindow(window, original) && sameBounds(window, original);
}

// A hover or scroll at a close-up's pixel.
function navigatesCloseUp(action) {
  return action.regionRef !== undefined && (action.type === "move" || action.type === "scroll");
}

// The first scan binds the batch. A same-app dialog, a changed program or a
// covering window can redirect input even if every app involved is permitted.
function targetRefusal(turn, windows, action) {
  // Invalidate a stale close-up even if the window guard also refuses input.
  if (focusedTargetChanged(turn, action.regionRef, windows, action)) return STALE_REGION;
  const original = turn.batchWindow;
  if (original === undefined) return "";
  const focused = permittedFocus(windows);
  if (!original || !sameFocusedWindow(focused, original)) return BATCH_TARGET_CHANGED;
  if (action.type === "drag") return dragPathRefusal(action, windows, original) ? BATCH_TARGET_CHANGED : "";
  return POINTER_ACTIONS.has(action.type) && windowAt(windows, action.x, action.y) !== focused ? BATCH_TARGET_CHANGED : "";
}

function focusedTargetChanged(turn, regionRef, windows, action) {
  const image = currentRegion(turn, regionRef);
  if (!image) return false;
  if (image.focus) {
    const focused = permittedFocus(windows);
    if (sameFocusedWindow(focused, image.focus) && pointerTargets(action, windows).every((target) => target === focused)) return false;
  } else {
    // A rectangle can span windows. A hover or scroll there goes to the window
    // under the pointer, which need not have keyboard focus, so both the focus
    // and the window at the pixel must still be the ones in the close-up. A
    // tooltip or menu the hover opened over the pixel stops a later scroll.
    if (action.type !== "move" && action.type !== "scroll") return false;
    const original = windowAt(image.regionWindows ?? [], action.x, action.y);
    if (sameWindow(uniqueFocus(windows), image.regionFocus)
        && sameWindow(windowAt(windows, action.x, action.y), original)) return false;
  }
  // Moving back later must not revive this reference or suppress a fresh image.
  turn.current.lastImages.delete(turn.imageKey);
  return true;
}

// Use the same scan as the screenshot masks. Neither the pointer nor a window
// seen earlier in the batch proves which window has focus now.
function focusedRegion(screen, windows) {
  const window = uniqueFocus(windows);
  if (!window) throw new Error("Could not verify the focused window.");
  if (deniedKind(window)) throw new Error("The focused window is restricted.");
  if (![window.x, window.y, window.width, window.height].every(Number.isSafeInteger)) {
    throw new Error("Could not verify the focused window's bounds.");
  }
  const x = Math.max(0, window.x);
  const y = Math.max(0, window.y);
  const width = Math.min(screen.width, window.x + window.width) - x;
  const height = Math.min(screen.height, window.y + window.height) - y;
  if (width <= 0 || height <= 0) throw new Error("The focused window has no visible area on the screen.");
  return {
    rect: { x, y, width, height },
    focus: windowSnapshot(window),
  };
}

function createActionLog(file, { now = () => new Date() } = {}) {
  return {
    file,
    write(entry) {
      if (!file) return;
      try {
        fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
        try { if (fs.statSync(file).size > LOG_LIMIT_BYTES) fs.renameSync(file, `${file}.1`); } catch { /* No log yet. */ }
        fs.appendFileSync(file, `${JSON.stringify({ time: now().toISOString(), ...entry })}\n`, { mode: 0o600 });
      } catch (error) {
        console.warn(`RT Computer Use could not write its action log: ${error.message}`);
      }
    },
  };
}

/**
 * The gate and session around a driver. deps:
 *   driver      screen(), capture(nativeRegion?), windows(options?), pointer()
 *               (options.popups: add unlisted menus and tooltips, marked unmanaged;
 *               "guard" puts one it can't place on top instead of failing)
 *               optional screenVersion changes on resize between reads
 *               optional activeWindowId() for windows with focusedByManager
 *               optional focusedWindow(id, active) for title waits on those windows
 *               optional watchWindowChanges(titleWindow, wake) for title and focus waits
 *               optional watchPointerTarget(id, exact, focusId) → { exact, changed, moved, sync(), stop() } during input checks
 *               move(x, y, active), button(number, down, active), keys(combo, active, hold?, confirmFocus?)
 *               (hold: async, runs with every key down; the keys are released after it)
 *               return false if cancelled before sending. Releases always run.
 *               type(text, signal, active, confirmFocus?) → number of characters sent
 *               allKeysUp() → true only after confirming no keys are down
 *               optional clipboardOwner() → the CLIPBOARD owner's window id, 0 for none
 *   encode      async (image, { width, height }, shouldStop) → { data: base64, mimeType } or null on interruption
 *   overlay     { state(view), mark(mark, questionId?), markVersion, protectPointer(action), settlePointer(ms), hideMarks({ ending }?), restoreQuestionMark() }
 *               optional draw(items, { seconds, origin }), clearDrawings() → Promise, restoreDrawings(), endDrawings(lingerMs)
 *   shortcuts   { claimEscape(handler), releaseEscape(), pauseEscape(fn) } or null
 *   revokeOwner (owner) → ends the owner's capabilities
 *   ownWindows  () → Set of window ids Raticode owns
 *   overlayWindows () → Set of the bar's, marks' and drawings' window ids
 *   screenLocked () → Promise of whether this computer's screen is locked, asked when the phone starts live voice
 *   phoneReady  () → { canStart, wakeWord, phoneWake }, what the window reported for the paired phone
 *   log         createActionLog(...)
 */
function createComputerControl({
  driver,
  encode,
  apps = computerApps(),
  overlay = null,
  shortcuts = null,
  onVoiceState = () => {},
  revokeOwner = () => {},
  ownWindows = () => new Set(),
  overlayWindows = () => new Set(),
  // Rem's own click-through marks: never a target, never in the window list.
  passThrough = () => new Set(),
  ownPid = 0,
  // The program names behind a window's pid (processNames reads /proc).
  programNames = processNames,
  log = createActionLog(""),
  now = () => Date.now(),
  permissions = () => ({ auto: false, seen: true }),
  approvalTimeoutMs = APPROVAL_TIMEOUT_MS,
  muteAnswerMs = MUTE_ANSWER_MS,
  limits = { sessionMs: MAX_SESSION_MS },
  // The user's action limit for a session, read as it starts; 0 means none.
  actionLimit = () => 0,
  phoneReady = () => ({}),
  screenLocked = async () => false,
  // Rem answers RT Computer Use's questions in sessions it directs: live voice the user talks
  // to Rem through, and the thread the window started for Rem's typed hand-over (directByRem).
  // ({ question, choices, view }) → { answer, ask_user } (backend /computer/rem-answer).
  onQuestion = null,
  // The work on Rem's goal ended (checkTurn, and live voice's turns): ({ goal, turn,
  // instruction, reply, ended, error }) → { outcome, message } (backend /computer/rem-check).
  onTurnEnded = null,
  // The user stopped RT Computer Use: (reason) → Rem's goal ends (backend /computer/goal-stop).
  onGoalStop = null,
  // What happened on the bar, for Rem's record of what RT Computer Use did: ({ owner, kind,
  // text, answer, by }) (backend /computer/activity, rem_computer_history.py). Never what
  // was typed or what a restricted window shows.
  onActivity = null,
}) {
  let session = null;
  // Voice reserves the bar and Escape between turns. It never grants access.
  // Each turn still has to claim its own capability and get fresh approvals.
  let voice = null;
  let screenshotsInProgress = 0;
  // Physical input belongs to the display. Stop can end the session while
  // the driver is still acknowledging a press or its matching release.
  let keyboardPending = false;
  let unconfirmedKeyboard = null;
  let buttonPending = false;
  let unconfirmedRelease = 0;
  // Whether a device watch on this display has shown Rem's own input as Rem's (ownShown).
  // Rem's input reaches the display the same way in every session, so a later session trusts
  // its watch from the start instead of the pointer's position.
  let ownInputShown = false;
  let lastEscape = -Infinity;
  const pending = new Map();
  // The check that runs while Rem's drawings are up (watchDrawings), or null.
  let drawingWatch = null;
  // Threads the window started with Rem's instruction while live voice was off, by owner:
  // { text, goal, stopped, replaced, turn }. Rem directs them, so their questions go to Rem
  // first, and when one ends its turn Rem settles its [goal] ({ id, turn }, rem_computer_goals)
  // and may send it back to work (checkTurn). [turn] is how its latest turn went:
  // { used, reason, paused, unanswered, refused, asked }, [asked] the words of the question or
  // permission nobody answered or the user refused, for Rem to show with Continue.
  const directedByRem = new Map();
  const freshTurn = () => ({ used: false, reason: "", paused: false, unanswered: false, refused: false, asked: "" });
  // Waiting for the session of an owner whose turn ended (checkTurn).
  const sessionEndWaiters = new Set();
  // Bumped on every change the paired phone could see, so the backend's watch returns
  // as soon as the bar changes instead of polling it.
  let version = 0;
  const watchers = new Set();
  let phoneWatchingUntil = 0;
  // How many messages the bar has shown (status's replyNumber).
  let replies = 0;
  // Why live voice from the phone ended, when that wasn't only the user's stop: { text, failed }.
  // The phone gets it with the ending, until the next session.
  let phoneEnding = null;
  let watchingTimer = null;
  let previewStoppedUntil = 0;
  let previewing = null;

  function tell(owner, kind, fields = {}) {
    if (!onActivity || !owner) return;
    Promise.resolve().then(() => onActivity({ owner, kind, ...fields })).catch(() => {});
  }

  function changed() {
    version++;
    for (const wake of [...watchers]) wake();
  }

  const watching = () => now() < phoneWatchingUntil;

  // Nothing else on the bar: it stays up only to say the phone is watching.
  function paintIdle(ended) {
    if (watching()) {
      overlay?.state({ active: true, idle: true, label: "Rem", status: "Your phone is watching the screen.", paused: false,
        steps: 0, approvals: [], watching: true });
    } else overlay?.state(ended ? { active: false, ended } : { active: false });
    changed();
  }

  function sessionActionLimit() {
    const limit = actionLimit();
    return Number.isSafeInteger(limit) && limit > 0 ? limit : Infinity;
  }

  function voiceView() {
    if (!voice) return {};
    const phase = !voice.micOn ? "starting" : voice.ready ? "listening" : "waiting-for-silence";
    // Muted: the window stopped listening (the bar's microphone button, M or "mute"). Only the
    // wake word, when it's on, still hears "unmute". The phone's card shows "Muted" too.
    if (voice.muted) {
      const muted = { voice: phase, muted: true, voiceStatus: "Muted" };
      if (session) return muted;
      if (voice.paused) return { ...muted, status: "You have control. Rem is paused." };
      return { ...muted, status: "Muted. Rem isn't listening.", hint: voice.spokenUnmute
        ? "Say “unmute” or click the microphone." : "Click the microphone, or press M in Raticode." };
    }
    // The bar's queue line shows how many instructions wait.
    const readiness = !voice.ready ? "Pause before speaking" : voice.holding ? "Input held" : "Listening";
    // A microphone that delivers no sound shows on the bar whatever else it says.
    const mic = voice.micOn ? micTrouble(voice.mic, voice.source) : null;
    const trouble = mic ? { voiceStatus: mic.short, micProblem: true } : {};
    // During a turn the main line still describes what Rem is doing.
    if (session) {
      if (!voice.micOn || session.paused || pending.size) return { voice: phase, ...trouble };
      return { voice: phase, voiceStatus: readiness, ...trouble };
    }
    if (voice.paused) return { voice: phase, status: "You have control. Rem is paused.", ...trouble };
    if (!voice.micOn) return { voice: phase, status: "Starting the microphone…" };
    if (mic) return { voice: phase, status: mic.detail, hint: mic.hint, ...trouble };
    return { voice: phase, status: readiness };
  }

  // What the user can say when live voice waits on them. A warning or the first permission
  // choice needs a click to allow.
  function voiceHint(current) {
    if (!voice) return {};
    const first = pending.values().next().value;
    if (first?.firstUse) return {};
    if (voice.muted) {
      if (first) return { hint: "Answer on the bar, or unmute to answer aloud." };
      return current.paused ? { hint: "Press Resume to give control back, or unmute to say “continue”." } : {};
    }
    if (first?.warning) return { hint: "Say “no” to deny, or click Allow once." };
    if (first?.kind === "question") {
      return { hint: first.choices.length > 2 ? "Say one of the choices, or “the first one”." : "Say your answer, “yes” or “no”." };
    }
    if (first) return { hint: "Say “yes” to allow or “no” to deny." };
    if (current.paused) return { hint: "Say “continue” or press Resume to give control back." };
    return {};
  }

  // What live voice just heard, so words that were taken, or taken wrong, don't look like
  // silence: the phrase Rem is still answering, or one that didn't answer what the bar asks.
  function heardLine(current) {
    if (!voice) return "";
    if (pending.size || current.paused) return voice.notAnswer ? `Heard ${voice.notAnswer}.` : "";
    return voice.heard ? `You said ${voice.heard}. Waiting for Rem.` : "";
  }

  function quotedWords(words) {
    const text = String(words || "").replace(/\s+/g, " ").trim();
    return text ? `“${text.length > HEARD_CHARS ? `${text.slice(0, HEARD_CHARS - 1).trimEnd()}…` : text}”` : "";
  }

  function view(extra = {}) {
    const current = session || voice;
    if (!current) return { active: false };
    const told = { ...voiceView(), ...voiceHint(current) };
    const heard = heardLine(current);
    if (heard) told.hint = [heard, told.hint].filter(Boolean).join(" ");
    return {
      active: true,
      label: current.label,
      status: current.status,
      paused: current.paused,
      ...(voice ? { voiceSource: voice.source, canMute: voice.micOn } : {}),
      ...(current.firstUse ? { firstUse: true, status: "Choose how Rem asks for permission" } : {}),
      steps: current.steps,
      ...told,
      approvals: [...pending.values()].map(({ id, kind, app, text, choices, note }) => ({ id, kind, app, text, choices, ...(note ? { note } : {}) })),
      ...extra,
    };
  }

  function show(status, { turn, ...extra } = {}) {
    if (voice?.nextWaiters.size) for (const wake of [...voice.nextWaiters]) wake();
    if (!session && !voice) return paintIdle();
    if (status && session) {
      session.status = status;
      session.statusRequest = turn;
    }
    // The paired phone is trusted like this desktop: its status (status() below) also
    // gets the reply and the queue, so it can show them on its card.
    const shown = view(voice ? { ...extra, hasThread: voice.hasThread, reply: voice.reply, failed: voice.failed,
      queue: barQueue() } : session?.reply ? { ...extra, reply: session.reply } : extra);
    overlay?.state(watching() ? { ...shown, watching: true } : shown);
    if (voice) onVoiceState(voiceState(voice.id));
    changed();
  }

  function barQueue() {
    return voice.queue.view().instructions.map(({ id, text, state }) => ({ id, text, state }));
  }

  function voiceState(id) {
    if (!voice || voice.id !== id) return { active: false };
    return { id, active: true, paused: session?.paused ?? voice.paused, waiting: pending.size > 0, interruption: voice.interruption,
      queue: voice.queue.view(), ...(voice.denied ? { denied: true } : {}) };
  }

  // Block immediately, before Resume can repaint the bar. A delayed endpoint
  // from an earlier interruption must not clear a newer one.
  function interruptVoice() {
    if (!voice) return;
    voice.interruption++;
    voice.ready = false;
    voice.notAnswer = "";
  }

  // Spoken words may change the plan: stop input that is under way. Rem's next
  // Computer call waits for the queue update, or for VOICE_HOLD_MS.
  // [soft]: only weak words ("no", "I mean") so far. Then input under way goes on, held
  // controls keep moving, and only new batches wait (heldInput); the screen isn't
  // changed by the hold, so Rem needn't look again. A soft hold never weakens a hard one.
  function holdInput(sequence, soft = false) {
    const was = voice.holding ? (voice.holdSoft ? "soft" : "hard") : "";
    voice.holding = sequence;
    voice.holdSoft = soft && was !== "hard";
    if (!was) voice.holdStartedAt = now();
    if (!voice.holdSoft) {
      voice.needsView = true;
      interruptInput();
    } else {
      // A weak word still ends an ordinary batch under way ("No, don't send it" must stop
      // the Enter that comes next); only held controls keep moving through a soft hold.
      const batch = session?.activeBatch;
      if (batch && !batch.heldOnly && !batch.voiceStopped) {
        batch.voiceStopped = true;
        voice.needsView = true;
        cancelWaits(batch);
        log.write({ event: "hold-stopped-batch", kind: "soft" });
      }
    }
    const kind = voice.holdSoft ? "soft" : "hard";
    if (kind !== was) log.write({ event: "hold", kind, ...(was ? { from: was } : {}) });
    clearTimeout(voice.holdTimer);
    voice.holdTimer = setTimeout(() => releaseInput(sequence, "timeout"), VOICE_HOLD_MS);
    voice.holdTimer.unref?.();
  }

  // [reason] goes in the action log with how long input was held (the phrase trace).
  function releaseInput(sequence, reason = "window") {
    if (!voice?.holding || sequence < voice.holding) return;
    log.write({ event: "hold-released", kind: voice.holdSoft ? "soft" : "hard", reason,
      ms: Math.max(0, Math.round(now() - (voice.holdStartedAt ?? now()))) });
    voice.holding = 0;
    voice.holdSoft = false;
    clearTimeout(voice.holdTimer);
    for (const resume of voice.waiters) resume();
    voice.waiters.clear();
    show();
  }

  // Ends the batch under way without ending the turn (see trackRequest).
  function interruptInput() {
    voice.steerEpoch++;
    session?.held?.runner.stop("voice");
    for (const turn of session?.requests || []) cancelWaits(turn);
  }

  // The message stays on the bar until a newer one replaces it or the user
  // dismisses it with its x button. The bar shows it as Markdown, so a list or a table
  // of results fits; the paired phone's card keeps its first 2,000 characters.
  function showReply(message, failed) {
    replies += 1;
    voice.reply = message.slice(0, 8000);
    voice.failed = failed;
    show();
  }

  // The bar's microphone button: the window owns the microphone, so it mutes or unmutes and
  // reports back (liveVoice "mute"). The bar shows the new state at once. Each click asks
  // for the opposite of what the last click asked for, not of the window's last report: two
  // fast clicks sent "mute" twice when the second came before the window answered the first.
  function toggleMute() {
    if (!voice?.micOn) return false;
    const muted = !voice.muted;
    voice.muted = muted;
    if (muted) voice.mic = null;
    const ask = voice.muteAsk = (voice.muteAsks = (voice.muteAsks || 0) + 1);
    clearTimeout(voice.muteTimer);
    const current = voice;
    voice.muteTimer = setTimeout(() => {
      if (voice !== current || voice.muteAsk !== ask) return;
      voice.muteAsk = 0;
      voice.muted = voice.reportedMuted === true;
      if (voice.muted) voice.mic = null;
      show();
    }, muteAnswerMs);
    show();
    onVoiceState({ ...voiceState(voice.id), muteRequest: muted, muteAsk: ask });
    return true;
  }

  function openVoiceThread() {
    if (voice?.hasThread) onVoiceState({ ...voiceState(voice.id), openThread: true });
  }

  // The bar's x button: hide the current reply or error until a new one arrives.
  function dismissReply() {
    if (!voice && session?.reply) {
      session.reply = "";
      show();
      return true;
    }
    if (!voice?.reply) return false;
    voice.reply = "";
    voice.failed = false;
    show();
    return true;
  }

  // Called synchronously at grant creation. Revoking existing capabilities
  // alone misses a cancelled turn still preparing its first tool server.
  function checkVoicePlan(owner, plan) {
    if (plan !== undefined && (!voice || voice.owner !== owner || !voice.plan || plan !== voice.plan)) {
      throw new Error("This live voice instruction ended.");
    }
  }

  function liveVoice(action, id, owner, interruption, message) {
    if (action === "start") {
      if (voice || session) throw new Error("Stop the current RT Computer Use session first.");
      if (!id || !owner) throw new Error("Live voice needs a thread.");
      phoneEnding = null;
      // No time limit: live voice runs until the user stops it or the renderer's quiet
      // timeout (Settings) ends it.
      voice = {
        id, owner, label: "Rem", paused: false, steps: 0, stepLimit: sessionActionLimit(), startedAt: now(),
        // Whose microphone feeds it: this desktop's, or the paired phone's.
        source: message?.source === "phone" ? "phone" : "desktop",
        // The user talks to Rem, who directs the queue: its questions go to Rem first.
        remDirected: message?.talkToRem === true,
        micOn: false, ready: true, interruption: 0, sequence: 0, reply: "", failed: false,
        queue: createInstructionQueue({ now }), holding: 0, holdSoft: false, waiters: new Set(), steerEpoch: 0,
        // Open worker turns waiting in computer_next, woken by any change (show).
        nextWaiters: new Set(),
      };
      // Continue on the banner of a session that ended: its unfinished instructions come
      // back, and each is reviewed again before Rem acts on it.
      const unfinished = Array.isArray(message?.resume) ? message.resume.filter(text => typeof text === "string" && text.trim()) : [];
      if (unfinished.length) voice.queue.apply(unfinished.slice(0, MAX_INSTRUCTIONS).map(text => ({ id: null, text })), "");
      lastEscape = -Infinity;
      shortcuts?.claimEscape(escape);
      show();
      if (voice.source === "phone") {
        // Someone away from the computer can't see that it's locked. Rem's own reply comes later and replaces this.
        void screenLocked().then(locked => {
          if (locked && voice?.id === id && !voice.reply) showReply(LOCKED_FOR_PHONE, true);
        }, () => {});
      }
    } else if (voice && voice.id === id) {
      const held = Number.isSafeInteger(message) ? message : message?.sequence;
      if (action === "hold" && owner === voice.owner && Number.isSafeInteger(held) && held > voice.holding) {
        holdInput(held, message?.soft === true);
        show();
      } else if (action === "update-queue" && owner === voice.owner && message && typeof message === "object") {
        // The renderer sends each update once, in the order the words were heard.
        const steer = voice.queue.apply(Array.isArray(message.items) ? message.items : null, String(message.heard || ""));
        if (steer) {
          voice.needsView = true;
          interruptInput();
        }
        if (Number.isSafeInteger(message.release)) releaseInput(message.release, "decided");
        show();
      } else if (action === "release" && owner === voice.owner && Number.isSafeInteger(held)) {
        releaseInput(held, RELEASE_REASONS.has(message?.reason) ? message.reason : "window");
      } else if (action === "trace" && owner === voice.owner && message && typeof message === "object") {
        log.write({ event: "phrase", ...phraseTrace(message) });
      } else if (action === "clear" && owner === voice.owner) {
        voice.queue.clearWaiting();
        show();
      } else if (action === "dispatch") {
        // One worker turn at a time works through the queue.
        if (owner !== voice.owner || !voice.ready || (session || voice).paused || pending.size || voice.plan
          || interruption !== voice.interruption || !Number.isSafeInteger(message?.sequence)
          || message.sequence <= voice.sequence) return { ...voiceState(id), accepted: false };
        voice.sequence = message.sequence;
        voice.plan = id + ":" + message.sequence;
        voice.turnCalls = 0;
        show();
      } else if (action === "finished" && owner === voice.owner && voice.plan
        && (message === voice.sequence || (message && typeof message === "object" && message.sequence === voice.sequence))) {
        voice.plan = null;
        // A turn that ended while the user had control leaves its instruction queued, so
        // giving control back starts it again.
        const ended = voice.queue.turnEnded({ keep: Boolean((session || voice).paused) });
        // Also fence a lost stream whose server still holds its capability.
        revokeOwner(owner);
        show();
        const state = { ...voiceState(id), ...ended };
        // Rem's goal left the queue, finished or dropped: Rem settles it before the next turn.
        const goal = voice.goal;
        if (goal && !voice.queue.view().instructions.some(item => item.text === goal.text)) {
          return followVoiceGoal(goal, state, typeof message?.reply === "string" ? message.reply : "");
        }
        return state;
      } else if (action === "working" && owner === voice.owner) {
        // The next queued instruction can start as soon as the reply arrives.
        voice.hasThread = true;
        show();
      } else if ((action === "reply" || action === "failure") && owner === voice.owner
        && typeof message === "string" && message.trim()) {
        showReply(message, action === "failure");
      } else if (action === "heard" && owner === voice.owner) {
        // The phrase Rem has now and hasn't answered, or "" once it has.
        const heard = quotedWords(message);
        if (heard !== (voice.heard || "")) {
          voice.heard = heard;
          show();
        }
      } else if (action === "listening") {
        voice.micOn = true;
        show();
      } else if (action === "mute" && owner === voice.owner && message && typeof message === "object") {
        // The window muted or unmuted live voice. A closed microphone has no trouble to show.
        // While a click's request is on its way, the bar already shows what it asked for, and
        // an older report would flip it back for a moment: only that request's answer counts.
        // Without that answer, it goes back to the window's last report (toggleMute).
        const ask = Number.isSafeInteger(message.ask) ? message.ask : 0;
        voice.spokenUnmute = message.spoken === true;
        voice.reportedMuted = message.muted === true;
        if (!voice.muteAsk || ask === voice.muteAsk) {
          clearTimeout(voice.muteTimer);
          voice.muteAsk = 0;
          voice.muted = message.muted === true;
          if (voice.muted) voice.mic = null;
          show();
        }
      } else if (action === "mic" && owner === voice.owner && message && typeof message === "object") {
        const problem = MIC_PROBLEMS.has(message.problem) ? message.problem : "";
        const label = typeof message.label === "string" ? message.label.trim().slice(0, 80) : "";
        // A microphone gone before it ever opened still leaves live voice on, so the bar
        // says it is away rather than "Starting the microphone…".
        const opened = problem === "away" && !voice.micOn;
        if (opened) voice.micOn = true;
        if (opened || problem !== (voice.mic?.problem || "")) {
          voice.mic = problem ? { problem, label } : null;
          show();
        }
      } else if ((action === "ready" || action === "waiting-for-silence")
        && interruption === voice.interruption && !pending.size && !(session || voice).paused) {
        voice.ready = action === "ready";
        show();
      } else if (action === "answer" && owner === voice.owner && interruption === voice.interruption
        && message && typeof message === "object") {
        const answered = spokenAnswer(String(message.reply || ""), String(message.words || ""));
        const notAnswer = answered.answered ? "" : quotedWords(message.words);
        if (voice && notAnswer !== (voice.notAnswer || "")) {
          voice.notAnswer = notAnswer;
          show();
        }
        return { ...voiceState(id), ...answered };
      } else if (action === "pause") pause("voice");
      // Live voice ended without the user stopping it (a quiet timeout, an error): Rem's goal
      // goes on without it.
      else if (action === "stop") {
        if (voice.source === "phone" && typeof message?.why === "string" && message.why.trim()) {
          replies += 1;
          phoneEnding = { text: message.why.trim().slice(0, 600), failed: message.failed === true };
        }
        stop(message?.lost === true ? "voice-lost" : "voice");
      }
    }
    return voiceState(id);
  }

  function clearStatus(turn) {
    // Removing a prompt still needs a repaint if another call took over the bar.
    if (session?.statusRequest !== turn) return show();
    const next = pending.values().next().value;
    if (next) return show(approvalStatus(next.kind), { turn: next.turn });
    if (session.paused) return show("You have control. Rem is paused.");
    const batch = session.activeBatch;
    if (batch?.actionStatus && batch.active()) return show(batch.actionStatus, { turn: batch });
    show("Rem is looking at your screen.");
  }

  function settle(id, answer) {
    const item = pending.get(id);
    if (!item) return false;
    pending.delete(id);
    item.turn.approvalId = null;
    clearTimeout(item.timer);
    item.resolve(answer);
    const directed = directedByRem.get(item.turn.current?.owner);
    // A question or approval nobody answered is asked again later; a refusal is the user's.
    if (directed && answer === null) directed.turn.unanswered = true;
    if (directed && answer === "deny") directed.turn.refused = true;
    if (directed && (answer === null || answer === "deny")) directed.turn.asked = item.text;
    if (voice && (answer === null || answer === "deny")) {
      // A refusal also drops what depended on it.
      voice.denied = true;
      voice.queue.clearWaiting();
    }
    clearStatus(item.turn);
    if (voice) voice.denied = false;
    return true;
  }

  // Calls sharing a grant share the last delivered image, but each owns
  // its waits and approvals.
  function trackRequest(current, grant, signal) {
    const live = () => !signal?.aborted && session === current && (!grant || grant.isActive());
    // Live voice steering ends the batch under way, but not the turn.
    const steered = () => Boolean(voice && voice.owner === current.owner && turn.epoch !== voice.steerEpoch);
    const active = () => live() && !steered() && !turn.voiceStopped;
    const turn = { current, active, live, epoch: voice?.steerEpoch ?? 0, driver: current.native || driver, waits: new Set(), imageKey: grant ?? current, signal, grant };
    current.requests.add(turn);
    return turn;
  }

  function cancelWaits(turn) {
    for (const cancel of turn.waits) cancel();
  }

  function cancelRequest(turn) {
    cancelWaits(turn);
    if (turn.approvalId) settle(turn.approvalId, null);
    else if (session?.statusRequest === turn) clearStatus(turn);
  }

  function end(reason) {
    const ended = session;
    if (reason !== "turn-ended") tell((ended || voice)?.owner, "stopped", { text: stopEnding(reason) });
    if (ended) {
      const directed = directedByRem.get(ended.owner);
      if (directed) {
        directed.turn.reason = reason;
        directed.turn.paused = Boolean(ended.paused);
      }
      ended.endReason = reason;
      session = null;
      ended.held?.runner.stop("stopped");
      // Rem's input it saw as Rem's counts for the sessions after it.
      if (ended.devices && !ended.native) ownShown(ended.devices);
      ended.devices?.stop();
      ended.native?.close();
      for (const turn of ended.requests) cancelRequest(turn);
      log.write({ event: "end", reason });
      for (const wake of [...sessionEndWaiters]) wake();
    }
    overlay?.hideMarks({ ending: true });
    // Drawings stay a few seconds past the end of the turn, to read with the reply.
    // Stop and every other ending clear them at once.
    if (reason !== "turn-ended") drawingWatch = null;
    else if (drawingWatch) drawingWatch.until = Math.min(drawingWatch.until, now() + LINGER_MS);
    overlay?.endDrawings?.(reason === "turn-ended" ? LINGER_MS : 0);
    if (voice && reason === "turn-ended" && ended) {
      voice.steps = ended.steps;
      voice.paused = ended.paused;
      return show();
    }
    if (voice) {
      // Live voice ended with Rem's goal still in its queue: the user's stop ends the goal,
      // anything else leaves it for the backend to start again without live voice.
      // [gone]: live voice is over, so an answer to go on now can't be acted on here.
      if (voice.goal) void reportGoal(voice.goal, { instruction: voice.goal.text, ended: stopEnding(reason), gone: true });
      clearTimeout(voice.holdTimer);
      clearTimeout(voice.muteTimer);
      for (const resume of voice.waiters) resume();
      const { id } = voice;
      voice = null;
      onVoiceState({ id, active: false, reason });
    }
    shortcuts?.releaseEscape();
    paintIdle(reason);
  }

  function stop(reason = "stopped") {
    // A thread Rem may send back to work goes no further, even between its turns.
    let following = false;
    for (const directed of directedByRem.values()) {
      if (!directed.stopped && !directed.replaced) following = true;
      directed.stopped ||= reason;
    }
    // The user's own stop ends Rem's goal too, even while it waits for its next turn.
    if (stopEnding(reason) === GOAL_ENDINGS.stopped && onGoalStop) {
      Promise.resolve().then(() => onGoalStop(reason)).catch(() => {});
    }
    if (!session && !voice) {
      // Stop on a bar that only says the phone is watching ends the preview.
      if (reason === "remote" || !watching()) return following;
      phoneWatchingUntil = 0;
      previewStoppedUntil = now() + PREVIEW_STOP_MS;
      paintIdle();
      return true;
    }
    const owner = (session || voice).owner;
    end(reason);
    revokeOwner(owner);
    return true;
  }

  // Esc pressed twice within a second stops Rem. The first press only arms it.
  function escape() {
    const time = now();
    if (time - lastEscape <= STOP_DOUBLE_MS) {
      lastEscape = -Infinity;
      stop("escape");
      return;
    }
    lastEscape = time;
    show(null, { hint: "Press Esc again to stop Rem." });
  }

  // Race only reads against cancellation. Input must finish its releases
  // before another batch can start, even when the turn has ended.
  async function readForTurn(turn, read, timeout) {
    if (!turn.active()) return null;
    const { promise, resolve } = Promise.withResolvers();
    const cancel = () => resolve(null);
    turn.waits.add(cancel);
    const timer = timeout === undefined ? undefined : setTimeout(cancel, timeout);
    try { return await Promise.race([read(), promise]); }
    finally { clearTimeout(timer); turn.waits.delete(cancel); }
  }

  async function readPointer(turn) {
    const { driver } = turn;
    const point = await readForTurn(turn, () => driver.pointer(), WATCH_MS).catch(() => null);
    return Number.isFinite(point?.x) && Number.isFinite(point?.y) ? point : null;
  }

  // A KDE app view follows its window when Rem's drag moves it, so the same
  // desktop pointer position now has other view coordinates. Shift what Rem last
  // confirmed by the same amount, or the move would look like a takeover.
  function followOrigin(turn) {
    const { current, driver } = turn;
    const origin = driver.origin;
    const last = current.origin;
    current.origin = origin ? { driver, x: origin.x, y: origin.y } : null;
    if (!origin || last?.driver !== driver || (last.x === origin.x && last.y === origin.y)) return;
    const shift = (point) => point && { x: point.x + last.x - origin.x, y: point.y + last.y - origin.y };
    current.point = shift(current.point);
    current.dragPoint = shift(current.dragPoint);
  }

  // Whether this turn's takeover check goes by input device rather than pointer position:
  // on X11 and XWayland once Rem's own input showed up as its own, in this session or an
  // earlier one (ownShown). Not in a KDE app view, whose portal input reaches XWayland
  // through the user's own seat. XWayland's pointer position can't decide on its own: it
  // stays where it was while the pointer is over a window that isn't XWayland's, and a game
  // that holds the pointer keeps it at its own point, where Rem's moves don't reach.
  function devicesWatched(turn) {
    const devices = turn.current.devices;
    return turn.driver === driver && !turn.current.native && Boolean(devices) && !devices.closed && ownShown(devices);
  }

  function ownShown(devices) {
    if (devices?.own) ownInputShown = true;
    return ownInputShown;
  }

  // Whether Rem's own input passed count, waiting up to ECHO_WAIT_MS for it: on KDE Plasma
  // it comes back through KWin a moment after the driver's sync.
  async function seenOwn(devices, count) {
    if (devices.own > count) return true;
    if (typeof devices.seenOwn !== "function") return false;
    return Boolean(await devices.seenOwn(count, ECHO_WAIT_MS).catch(() => false));
  }

  // Whether Rem can go on from the pointer at [point], which becomes Rem's idea of where the
  // pointer is ([refresh]). Moving the mouse never pauses Rem, whoever moved it: the user
  // pauses Rem with Pause on the bar or by saying "pause". Before, a pointer away from where
  // Rem left it paused Rem, and on XWayland and in games that hold the pointer it often was
  // without the user touching the mouse. A point Rem must press at or pass through exactly
  // (an approved close-up press, a drag's path) still has to hold: when the pointer isn't
  // there, nothing is pressed there, and turn.pointerProblem says why. Before any other
  // press ([press]), the user mustn't have moved the pointer more than PRESS_SLACK_PX since
  // Rem moved it: by the input devices where they tell the user's hand apart, since a game
  // may hold the pointer elsewhere, else by its position.
  function checkPointer(turn, point, { refresh = true, exact = null, press = false } = {}) {
    const { current } = turn;
    turn.pointerProblem = "";
    if (!turn.active() || current.paused) return false;
    followOrigin(turn);
    if (!point) {
      turn.pointerProblem = POINTER_UNREAD;
      return false;
    }
    // Only a confirmed move advances a continuous drag. Even one pixel can leave the
    // checked path or redirect an approved press.
    const expected = exact ?? current.dragPoint;
    const off = (from) => Math.round(Math.max(Math.abs(point.x - from.x), Math.abs(point.y - from.y)));
    if (expected && off(expected) > 0) {
      turn.pointerProblem = POINTER_MOVED;
      log.write({ event: "pointer-moved", off: off(expected) });
      return false;
    }
    if (press && !expected) {
      const watched = devicesWatched(turn);
      const moved = watched ? (current.userMotion || 0) > PRESS_SLACK_PX : Boolean(current.point) && off(current.point) > PRESS_SLACK_PX;
      if (moved) {
        turn.pointerProblem = POINTER_MOVED;
        log.write({ event: "pointer-moved", by: watched ? "device" : "position", ...(watched ? {} : { off: off(current.point) }) });
        return false;
      }
    }
    if (refresh) current.point = point;
    return true;
  }

  // Rem pauses and ends whatever input is under way: the user chose Pause, said "pause", or
  // pressed a key while Rem held keys. [detail] goes in the log, so a pause can be traced.
  function takeover(current, reason, detail = {}) {
    current.paused = true;
    current.held?.runner.stop("takeover");
    interruptVoice();
    // The queue stays: the user may be reaching for the bar to read it. Rem
    // looks at the screen again before acting after Resume.
    if (voice) voice.needsView = true;
    // The user has the mouse and may copy something in the very app Rem copied from,
    // which keeps the same clipboard owner. Rem's copy no longer counts.
    current.copiedOwner = null;
    for (const request of current.requests) cancelWaits(request);
    log.write({ event: "paused", reason, ...detail });
    tell(current.owner, "paused");
    show("You have control. Rem is paused.");
  }

  // Input from a device other than Rem's own: the user's mouse, touchpad or keyboard. The
  // mouse never pauses Rem, neither moving it nor its buttons, so clicking the bar's own
  // buttons doesn't either. A key does only while Rem holds keys or looks around, where the
  // user's keys and Rem's held ones would mix; typing elsewhere between Rem's actions
  // doesn't. How far the user's hand moves the pointer after Rem's last move only keeps
  // Rem's next press from landing there (checkPointer). It waits for a baseline after
  // Resume or an answer on the bar.
  function userInput(current, event) {
    if (session !== current || current.paused || current.native) return;
    // Until Rem's own input has shown up as its own on this display, it may come through
    // the user's devices instead.
    if (!current.devices || !ownShown(current.devices) || !current.point) return;
    if (event.kind === "motion") current.userMotion = (current.userMotion || 0) + Math.abs(event.dx) + Math.abs(event.dy);
    else if (event.kind === "key" && current.holding) takeover(current, "keyboard", { by: "device", input: "key" });
  }

  // The user's Pause: the bar's button or "pause" said to live voice. Rem stops what it's
  // doing, keeps the queue and waits for Resume or "continue", as after any pause. Between
  // live voice's instructions it holds the next one back. False when there's nothing to pause.
  function pause(reason = "button") {
    if (session) {
      if (session.paused) return false;
      takeover(session, reason);
      return true;
    }
    if (!voice || voice.paused) return false;
    voice.paused = true;
    interruptVoice();
    voice.needsView = true;
    log.write({ event: "paused", reason });
    tell(voice.owner, "paused");
    show();
    return true;
  }

  // Starts the session's device watch when the driver has one. Its promise settles to the
  // watch, or null without one, so look and during can wait for it before any input.
  function watchDevices(current) {
    if (typeof driver.watchInput !== "function") return;
    current.watchingDevices = Promise.resolve()
      .then(() => driver.watchInput((event) => userInput(current, event)))
      .catch(() => null)
      .then((watch) => {
        if (session !== current) {
          watch?.stop();
          return null;
        }
        current.devices = watch;
        return watch;
      });
  }

  // Only a prompt blocking input owns the pointer. A parallel question must
  // never mask a takeover in the middle of a drag, a wait or typing.
  function answeringPrompt(current) {
    return overlay && (current.activeBatch ? Boolean(current.activeBatch.approvalId) : pending.size > 0);
  }

  function claim(owner, label) {
    const current = session || voice;
    if (current && current.owner !== owner) {
      throw new Error(`${current.label} is using this computer in another thread. Wait until it finishes, or ask the user to stop it.`);
    }
    if (session) {
      // Live voice has no time limit; a turn without it keeps the cap.
      if (voice?.owner !== session.owner && now() - session.startedAt > limits.sessionMs) {
        stop("time");
        throw new Error("This RT Computer Use session reached its 30-minute limit. Tell the user what you finished.");
      }
      return session;
    }
    phoneEnding = null;
    session = {
      owner, label: String(label || "Rem").slice(0, 60), startedAt: voice?.startedAt ?? now(), steps: voice?.steps ?? 0,
      stepLimit: voice?.stepLimit ?? sessionActionLimit(),
      permissions: permissions(),
      approvedApps: new Set(), enterApps: new Set(), requests: new Set(), lastImages: new WeakMap(), typed: new WeakMap(),
      // The CLIPBOARD's owner window after Rem's own ctrl+c or ctrl+x, or null.
      copiedOwner: null,
      paused: voice?.paused ?? false, acting: false, point: null, status: "Rem is looking at your screen.",
    };
    watchDevices(session);
    if (!voice) shortcuts?.claimEscape(escape);
    const directed = directedByRem.get(owner);
    if (directed) directed.turn.used = true;
    log.write({ event: "start", label: session.label });
    show();
    return session;
  }

  // A random id, so an answer queued on the phone or sent after a restart can't settle a
  // newer request. It keeps the "a" and up to nine digits phones already accept.
  function approvalId() {
    let id;
    do id = `a${String(crypto.randomInt(1e9)).padStart(9, "0")}`; while (pending.has(id));
    return id;
  }

  function approvalStatus(kind) {
    return kind === "question" ? "Rem has a question." : "Rem is waiting for your OK.";
  }

  function ask(turn, kind, text, { app = "", choices = [], mark, warning = false, firstUse = false } = {}) {
    if (!warning && turn.current.permissions.seen && turn.current.permissions.auto === true && (kind === "app" || kind === "action")) {
      log.write({ event: "answer", kind, allowed: true, automatic: true });
      return "allow";
    }
    const id = approvalId();
    // Nothing Rem drew stays up to speak for Raticode or a window beside the question.
    void clearDrawings();
    if (mark) overlay?.mark(mark, id);
    turn.approvalId = id;
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        const item = pending.get(id);
        if (settle(id, null)) tell(item.turn.current.owner, item.kind === "question" ? "question" : "permission", { text: item.text });
      }, approvalTimeoutMs);
      timer.unref?.();
      pending.set(id, { turn, id, kind, app, text: String(text).slice(0, 300), choices, resolve, timer, warning, firstUse });
      interruptVoice();
      show(approvalStatus(kind), { turn });
      if (kind === "question" && !firstUse && !warning) askRem(id);
    });
  }

  // A question in a session Rem directs goes to Rem first, while the bar shows it too:
  // whichever answers first counts. Rem answers only a question, never an approval or a
  // warning, never with Stop, and never gives control back after a takeover. While Rem looks,
  // and when nothing the user said settles it, a note under the question says so; it goes
  // with the question once anyone answers.
  function askRem(id) {
    const item = pending.get(id);
    const owner = item?.turn.current.owner;
    const live = voice?.remDirected && voice.owner === owner ? voice : null;
    if (!item || !onQuestion || (!live && !directedByRem.has(owner))) return;
    let view;
    if (live) {
      const queued = live.queue.view();
      view = { queue: queued.instructions.map(({ text, state }) => ({ text, state })), finished: queued.finished };
    } else view = { queue: [{ text: directedByRem.get(owner).text, state: "running" }], finished: [] };
    const leave = (note) => {
      if (pending.get(id) !== item) return;
      item.note = note;
      show();
    };
    leave(CHECKING_NOTE);
    Promise.resolve()
      .then(() => onQuestion({ question: item.text, choices: item.choices, view }))
      .then((result) => {
        if (pending.get(id) !== item) return;
        const said = typeof result?.answer === "string" ? result.answer.replace(/\s+/g, " ").trim().slice(0, 300) : "";
        if (said && !STOP_ANSWER.test(said) && answer(id, said, { fromRem: true })) {
          const line = `Answered from what you said: “${said}”`;
          if (live && voice === live) showReply(line, false);
          else if (session?.owner === owner) {
            // Without live voice the session keeps the line in the bar's message area.
            replies += 1;
            session.reply = line;
            show();
          }
          return;
        }
        const why = typeof result?.ask_user === "string" ? result.ask_user.replace(/\s+/g, " ").trim().slice(0, 300) : "";
        leave(why ? `Rem needs you: ${why}` : UNSETTLED_NOTE);
      }, () => leave(UNSETTLED_NOTE));
  }

  // The window started RT Computer Use's thread for Rem's typed instruction (admin
  // "instruct" with live voice off): its questions go to Rem first, and when a turn ends Rem
  // settles [goal] ({ id, turn }, the goal Rem keeps for it) and may send it back (checkTurn).
  function directByRem(owner, text, goal = null) {
    if (typeof owner !== "string" || !owner) return false;
    // Newer work from Rem: older threads aren't sent back to work any more.
    for (const directed of directedByRem.values()) directed.replaced = true;
    directedByRem.delete(owner);
    directedByRem.set(owner, {
      text: String(text || "").slice(0, 500), goal: goal?.id ? { id: goal.id, turn: goal.turn } : null,
      stopped: "", replaced: false, turn: freshTurn(),
    });
    // Only the few newest: a thread that never used the computer can't keep its entry forever.
    while (directedByRem.size > DIRECTED_KEPT) directedByRem.delete(directedByRem.keys().next().value);
    return true;
  }

  // Resolves once [owner] holds no session, or after [ms].
  function sessionEnded(owner, ms) {
    if (session?.owner !== owner) return Promise.resolve();
    return new Promise((resolve) => {
      const done = () => {
        clearTimeout(timer);
        sessionEndWaiters.delete(done);
        resolve();
      };
      const timer = setTimeout(done, ms);
      timer.unref?.();
      sessionEndWaiters.add(done);
    });
  }

  // How the window, not the turn itself, ended a directed thread's turn, or "".
  function turnStop(directed, turn) {
    if (directed.stopped) return stopEnding(directed.stopped);
    if (turn.reason && turn.reason !== "turn-ended") return stopEnding(turn.reason);
    if (turn.paused) return GOAL_ENDINGS.paused;
    if (turn.refused) return GOAL_ENDINGS.refused;
    if (turn.unanswered) return GOAL_ENDINGS.unanswered;
    return "";
  }

  // Tells the backend how the work on Rem's [goal] ended; resolves with its answer, or null.
  async function reportGoal(goal, fields) {
    if (!goal?.id || !onTurnEnded) return null;
    try {
      return await onTurnEnded({ goal: goal.id, turn: goal.turn, ...fields });
    } catch {
      return null;
    }
  }

  // The window heard RT Computer Use's thread for Rem's typed instruction end a turn, with
  // [reply], its final words. [stopped]: the user stopped the turn in the thread; [failed]:
  // the turn failed with [error]; [taken]: the user sent the thread their own message.
  // Rem settles its goal (onTurnEnded, backend /computer/rem-check) and answers
  // { outcome, message }: outcome "continue" with the message the thread gets to go back to
  // work now, else why it doesn't (the backend may still start it again later). A stop
  // that comes while Rem checks wins.
  async function checkTurn(owner, { reply = "", stopped = false, failed = false, error = "", taken = false } = {}) {
    const directed = typeof owner === "string" ? directedByRem.get(owner) : null;
    if (!directed) return { outcome: "not-directed", message: "" };
    if (stopped) directed.stopped ||= "thread";
    await sessionEnded(owner, TURN_END_WAIT_MS);
    const turn = directed.turn;
    directed.turn = freshTurn();
    const settled = (outcome) => {
      if (directedByRem.get(owner) === directed) directedByRem.delete(owner);
      log.write({ event: "turn-check", outcome });
      return { outcome, message: "" };
    };
    // Newer work from Rem took over: its own goal is the one Rem follows now.
    if (directed.replaced) return settled("replaced");
    // A session still open for this owner is a turn the window didn't hear end.
    if (session?.owner === owner) return settled("replaced");
    let ended = taken ? GOAL_ENDINGS.paused : turnStop(directed, turn);
    // Live voice started meanwhile: the goal goes on in its queue, from the backend.
    if (!ended && voice) ended = GOAL_ENDINGS.lost;
    if (!ended) ended = failed ? "failed" : turn.used ? "turn-ended" : "idle";
    const result = await reportGoal(directed.goal, {
      instruction: directed.text,
      reply: String(reply || "").slice(0, 4000),
      ended,
      ...(failed ? { error: String(error || "").slice(0, 4000) } : {}),
      ...(turn.asked && (ended === GOAL_ENDINGS.unanswered || ended === GOAL_ENDINGS.refused) ? { asked: turn.asked } : {}),
    });
    const outcome = typeof result?.outcome === "string" ? result.outcome : "unknown";
    const message = typeof result?.message === "string" ? result.message.trim().slice(0, 2000) : "";
    if (outcome !== "continue" || !message) return settled(outcome === "continue" ? "unknown" : outcome);
    // Whatever the user did while Rem looked counts first, and Rem hears so.
    const later = turnStop(directed, freshTurn()) || (session || voice ? GOAL_ENDINGS.lost : "");
    if (later) {
      await reportGoal(directed.goal, { instruction: directed.text, ended: later, gone: true });
      return settled(later);
    }
    log.write({ event: "turn-check", outcome });
    return { outcome, message };
  }

  async function confirmWarning(turn, reason) {
    log.write({ event: "warning", reason });
    const answer = await ask(turn, "action", "Warning: " + reason + " Allow only if you intended this.", { warning: true });
    const allowed = answer === "allow" && turn.active() && !turn.current.paused;
    log.write({ event: "warning-answer", allowed });
    // Nobody answered: Rem asks again later. Refused: the user's stop.
    if (!allowed && turn.active()) stop(answer === null ? "unanswered" : "user-stop");
    else if (allowed) clearStatus(turn);
    return allowed;
  }

  // Only the authenticated backend calls this, before the provider starts.
  // The grant already exists so Stop and expiry can cancel a pending review.
  async function review(text, grant) {
    // Live voice reviews each instruction as Rem takes it (reviewInstruction).
    if (voice?.owner === grant.owner) return true;
    const reason = warningReason(text);
    if (!reason) return true;
    const current = claim(grant.owner, grant.label);
    const turn = trackRequest(current, grant);
    try { return await confirmWarning(turn, reason); }
    finally { current.requests.delete(turn); }
  }

  function annotate(windows, options) {
    const own = ownWindows();
    const through = passThrough();
    const programs = new Map();
    const programsOf = (pid) => {
      if (!pid) return [];
      if (!programs.has(pid)) programs.set(pid, programNames(pid, options));
      return programs.get(pid);
    };
    return windows.filter((window) => !through.has(window.id)).map((window) => ({
      ...window,
      own: own.has(window.id) || Boolean(ownPid && window.pid === ownPid),
      // Windows' driver names each window's program itself; elsewhere /proc does.
      programs: Array.isArray(window.programs) ? window.programs : programsOf(window.pid),
    }));
  }

  // The window that owns the CLIPBOARD (0 for none), or null when it can't be read.
  async function readClipboardOwner(turn) {
    const { driver } = turn;
    if (typeof driver.clipboardOwner !== "function") return null;
    const owner = await readForTurn(turn, () => driver.clipboardOwner(), WATCH_MS).catch(() => null);
    return Number.isInteger(owner) ? owner : null;
  }

  // Whether the clipboard still holds what Rem copied: its owner is the one Rem's last
  // ctrl+c or ctrl+x left, read again now.
  async function clipboardHoldsCopy(turn) {
    const copied = turn.current.copiedOwner;
    return Boolean(copied) && await readClipboardOwner(turn) === copied;
  }

  // After Rem's ctrl+c or ctrl+x went out, remember the CLIPBOARD's owner once it shows
  // the copy took effect: a different owner than before the keys, or the one Rem's last
  // copy left. A copy with nothing selected leaves the user's clipboard and its owner as
  // they were, so nothing is remembered and the next paste asks.
  async function rememberCopy(turn, before, previous) {
    const { current } = turn;
    if (before === null) return;
    const started = now();
    while (turn.active() && !current.paused) {
      const owner = await readClipboardOwner(turn);
      if (owner === null || !turn.active() || current.paused) return;
      if (owner && (owner !== before || owner === previous)) {
        current.copiedOwner = owner;
        return;
      }
      if (now() - started >= COPY_SETTLE_MS) return;
      if (await waitFor(turn, COPY_POLL_MS) === "interrupted") return;
    }
  }

  // X11's window manager leaves menus, tooltips, launchers such as rofi and screen locks
  // out of its list. One Rem may not use counts like any other protected window: masked in
  // pictures and refused for input. The rest join only when options asks for them. The bar
  // moves out of a click's way by itself, so it isn't one of them.
  function isListed(window) {
    return !window.unmanaged || (Boolean(deniedKind(window)) && !overlayWindows().has(window.id));
  }

  function annotateListed(windows) {
    return annotate(windows).filter(isListed);
  }

  async function readWindows(turn, timeout, options) {
    const { driver } = turn;
    const windows = await readForTurn(turn, () => driver.windows(options ?? GUARD_POPUPS), timeout);
    return windows && (options ? annotate(windows) : annotateListed(windows));
  }

  async function readDesktopWindows(turn, timeout) {
    const list = await readForTurn(turn, () => driver.desktopWindows(), timeout);
    return list && { ...list, windows: annotate(list.windows, { requireExecutable: true }) };
  }

  // Name each listed window with its handle, giving a window seen for the first time the
  // next one. `complete` is "x11" or "kde" for a whole list of that kind, or "" for part
  // of one. Once a whole list of a kind was shown, a window first named later is new:
  // something opened it since, such as ctrl+n in a browser. Returns { ref, fresh } per
  // window, or null for one without a handle.
  function nameWindows(current, windows, complete = "") {
    const handles = current.handles ??= { refs: new Map(), keys: new Map(), next: 1, listed: new Set() };
    const named = windows.map((window) => {
      const key = deniedKind(window) ? "" : windowKey(window);
      if (!key) return null;
      let ref = handles.refs.get(key);
      if (ref) return { ref, fresh: false };
      ref = `w${handles.next++}`;
      handles.refs.set(key, ref);
      handles.keys.set(ref, key);
      if (handles.refs.size > MAX_HANDLES) {
        const [oldKey, oldRef] = handles.refs.entries().next().value;
        handles.refs.delete(oldKey);
        handles.keys.delete(oldRef);
      }
      return { ref, fresh: handles.listed.has(key.slice(0, 3)) };
    });
    if (complete) handles.listed.add(complete);
    return named;
  }

  // The kind of window a handle names, "x11" or "kde"; throws for anything else.
  function handleKind(current, handle) {
    if (typeof handle !== "string" || !WINDOW_HANDLE.test(handle)) {
      throw new Error('Give window as a handle such as "w3" from windows or desktopWindows.');
    }
    const key = current.handles?.keys.get(handle);
    if (!key) throw new Error(UNKNOWN_HANDLE);
    return key.slice(0, 3);
  }

  // The window in `windows` that a handle names, or null once it closed.
  function windowByHandle(current, windows, handle) {
    const key = current.handles?.keys.get(handle);
    return (key && windows?.find((window) => windowKey(window) === key)) || null;
  }

  // The handles Rem already showed for these windows, for a message that asks it to pick one.
  function knownHandles(current, windows) {
    const refs = windows.map((window) => current.handles?.refs.get(windowKey(window))).filter(Boolean);
    return refs.length ? ` (${refs.join(", ")})` : "";
  }

  // Keep this list separate from the X11 stack: it has neither trustworthy
  // stacking order nor input coordinates. Never return PIDs or bus names.
  async function desktopDetails(turn, result) {
    const list = await readDesktopWindows(turn);
    if (!list) {
      result.note = "KDE window lookup failed. Only XWayland windows are listed. Native apps may still be running.";
      return;
    }
    result.note = "KDE desktopWindows includes background windows across displays. Never use desktopBounds for input. "
      + (driver.wayland ? "For native apps use waylandApp for a separate verified image and input. "
        : "Only XWayland windows support screenshots, clicks and typing. ");
    if (list.omitted) {
      result.desktopWindowsOmitted = list.omitted;
      if (list.limit) result.note += `Rem checked the first ${list.limit} windows. `;
      result.note += "The KDE list is incomplete. Other apps may be running. Rem cannot verify a single native Firefox window.";
    } else {
      result.note += "A single regular Firefox window can accept an approved HTTPS tab.";
    }
    const names = nameWindows(turn.current, list.windows, list.omitted ? "" : "kde");
    result.desktopWindows = list.windows.map((window, index) => {
      const kind = deniedKind(window);
      if (!kind && !window.hidden && window.programs.length) turn.current.screenWarning ||= warningReason(window.title);
      // A dialog, such as a Save dialog from the desktop portal, gets its own view.
      const native = driver.wayland && !list.omitted && !window.hidden && (!window.popup || window.dialog)
        && window.programs.length && !kind;
      return {
        ...(names[index] ? { window: names[index].ref } : {}),
        ...(names[index]?.fresh ? { new: true } : {}),
        app: kind ? KIND_NAMES[kind] : screenText(appLabel(window)),
        ...(native ? { waylandApp: screenText(appLabel(window)) } : {}),
        ...(native && window.dialog ? { dialog: true } : {}),
        title: kind || window.hidden || !window.programs.length ? "(hidden)" : screenText(window.title),
        minimized: window.minimized, controllable: Boolean(native), desktopBounds: window.desktopBounds,
      };
    });
  }

  // Keep the pointer watcher running during passive delays. A stop or takeover
  // also settles the wait if a window scan is still in flight.
  // ends, when given, gets ends.finish(result) to end the wait early with that result.
  async function waitFor(turn, ms, { checkWindows, focusId, titleWindow, last = false, ends } = {}) {
    const { driver } = turn;
    const { current } = turn;
    if (!turn.active() || current.paused) return "interrupted";
    const result = await new Promise((resolve, reject) => {
      let poll;
      let finalPoll;
      let replyScan;
      let unwatch;
      const finish = (result, complete = resolve) => {
        if (!turn.waits.delete(cancel)) return;
        clearTimeout(deadline);
        clearTimeout(poll);
        clearTimeout(finalPoll);
        clearTimeout(replyScan);
        unwatch?.();
        complete(result);
      };
      const cancel = () => finish("interrupted");
      turn.waits.add(cancel);
      if (ends) ends.finish = (result) => finish(result);
      const deadline = setTimeout(() => {
        // If between scans, take one last sample.
        if (finalPoll) {
          clearTimeout(finalPoll);
          void check();
        }
        // Even immediately available X11 replies take several promise steps.
        // A nextTick queued from a microtask runs after those steps drain,
        // before another timer or display I/O can run.
        if (last && checkWindows) queueMicrotask(() => process.nextTick(finish, "timeout"));
        else queueMicrotask(() => finish("timeout"));
      }, ms);
      if (!checkWindows) return;
      const titleId = titleWindow?.focusedByManager && driver.focusedWindow ? titleWindow.id : undefined;
      const polling = () => turn.waits.has(cancel);
      async function check(unchanged) {
        try {
          // Only a verified, unchanged target can skip a scan.
          if (unchanged && focusId && driver.activeWindowId) {
            const active = await driver.activeWindowId();
            if (!polling()) return;
            if (active === focusId) return unchanged();
          }
          if (unchanged && titleId) {
            const focused = await driver.focusedWindow(titleId, polling);
            if (!polling()) return;
            const result = focused && checkWindows(focused.targetChanged ? [] : annotate([focused]), false);
            if (result === "timeout") return finish(result);
            if (focused && !result) return unchanged();
            // A verified match can survive a slow refresh of the other
            // windows. An uncertain or lost target invalidates the old list.
            if (result !== "title_matched") turn.titleScan = { windows: null };
          }
          const previous = turn.titleScan;
          const priorFocus = previous?.focused;
          const windows = await driver.windows(GUARD_POPUPS);
          if (!polling()) return;
          // A concurrent title poll invalidated or replaced this observation.
          if (titleId && turn.titleScan !== previous) return unchanged?.();
          const result = checkWindows(annotateListed(windows));
          // The full scan may have read the target before a newer title poll.
          if (previous?.focused !== priorFocus && result !== "target_changed") {
            turn.titleScan.focused = previous.focused;
          }
          if (result) finish(result);
          else unchanged?.();
        } catch (error) { finish(error, reject); }
      }
      // Share a single scan between regular polls and bursts of notifications.
      // A change during a scan requests one follow-up, never parallel scans.
      let scanning = false;
      let pendingChange = false;
      let nextWake = 0;
      function schedulePoll() {
        scanning = false;
        const delay = pendingChange ? Math.max(0, nextWake - now()) : WATCH_MS;
        poll = setTimeout(() => {
          scanning = true;
          pendingChange = false;
          nextWake = now() + WINDOW_EVENT_INTERVAL_MS;
          void check(schedulePoll);
        }, delay);
      }
      // A batch-ending wait has no next action to recheck focus. Start independently
      // of a slow regular poll, then retry only after each unchanged reply.
      function checkFinal() {
        finalPoll = null;
        void check(() => { finalPoll = setTimeout(checkFinal, 1); });
      }
      // A large window list can take longer than the final 10 ms. Start a
      // full scan within the reply's freshness limit while title polls continue.
      if (titleId) replyScan = setTimeout(() => check(), Math.max(ms / 2, ms - WATCH_MS / 2));
      if (last) finalPoll = setTimeout(checkFinal, Math.max(ms / 2, ms - FINAL_FOCUS_LEAD_MS));
      schedulePoll();
      unwatch = driver.watchWindowChanges?.(titleWindow?.id, () => {
        if (pendingChange || !turn.waits.has(cancel)) return;
        pendingChange = true;
        if (!scanning) {
          clearTimeout(poll);
          schedulePoll();
        }
      });
    });
    return !turn.active() || current.paused ? "interrupted" : result;
  }

  function stopReason({ current, signal, live }) {
    if (signal?.aborted) return "The caller disconnected.";
    if (live?.()) {
      return "Rem stopped this batch because the user spoke. Nothing more was sent. "
        + "Observe the screen again and continue with your instruction.";
    }
    return session === current || current.endReason === "turn-ended"
      ? "Rem stopped because this turn ended."
      : "The user stopped Rem.";
  }

  // Ends the session at the user's action limit and tells Rem why.
  function actionLimitReached(turn, done = 0) {
    const limit = turn.current.stepLimit;
    stop("steps");
    const stopped = `RT Computer Use stopped after ${limit.toLocaleString("en-US")} ${limit === 1 ? "action" : "actions"}, the action limit set in Settings. Tell the user what you finished and that they can raise or turn off the limit.`;
    return { result: { done, stopped }, skipObservation: true };
  }

  function interrupted(turn, { done = 0, stopped }) {
    // Keep any partial input count. Drop conditional wait results on interruption.
    // A pointer Rem couldn't read or that isn't where it must be stops the batch, unpaused.
    const problem = turn.active() && !turn.current.paused ? turn.pointerProblem : "";
    if (problem) return { result: { done, stopped: stopped ? `${stopped} ${problem}` : problem } };
    if (turn.active()) return { result: { done, paused: true, ...(stopped ? { stopped } : {}), message: PAUSED_MESSAGE } };
    const reason = stopReason(turn);
    return { result: { done, stopped: stopped ? `${stopped} ${reason}` : reason } };
  }

  async function readScreen(turn, timeout) {
    const { driver } = turn;
    const size = await readForTurn(turn, () => driver.screen(), timeout);
    if (!size) return null;
    // All turns share the display. A resize invalidates earlier close-ups even
    // if the display later returns to the same dimensions.
    const { current } = turn;
    const version = driver.screenVersion;
    if (current.screen?.width !== size.width || current.screen?.height !== size.height || current.screen?.version !== version) {
      current.screen = { width: size.width, height: size.height, version };
    }
    return current.screen;
  }

  // Do not report labels behind another window, even if the app still marks
  // them visible. A ref is local to this observation and grants no authority.
  function visibleControls(controls, windows, screen, scaledBounds) {
    const above = windows.slice(windows.findIndex((window) => window.focused) + 1);
    const prefix = crypto.randomBytes(4).toString("hex");
    return controls.filter(({ bounds: rect }) => {
      const right = rect.x + rect.width;
      const bottom = rect.y + rect.height;
      if (rect.x < 0 || rect.y < 0 || right > screen.width || bottom > screen.height) return false;
      return !above.some((other) => rect.x < other.x + other.width && other.x < right
        && rect.y < other.y + other.height && other.y < bottom);
    }).map((control, index) => ({ ...control, ref: `${prefix}-${index + 1}`, bounds: scaledBounds(control.bounds) }));
  }

  // The windows with the open menus and tooltips of the apps Rem may show, where X11
  // stacks them. The window manager's list leaves those out, and without them a
  // composited picture shows the app as if its menu had never opened. A menu counts as
  // the app's when the X server reports the same process for both.
  async function windowsWithMenus(turn) {
    const stack = await readWindows(turn, undefined, WITH_POPUPS).catch(() => null) ?? await readWindows(turn);
    const shown = (w) => !w.popup && w.app && w.programs.length && !deniedKind(w);
    const pids = new Set(stack?.filter(shown).map((w) => w.pid));
    return stack && stack.filter((w) => isListed(w) || pids.has(w.pid));
  }

  function sameStack(a, b) {
    return a?.length === b?.length && a.every((w, i) =>
      sameFocusedWindow(w, b[i]) && w.popup === b[i].popup && w.focused === b[i].focused
      && deniedKind(w) === deniedKind(b[i]) && w.programs[0] === b[i].programs[0]);
  }

  // Rootless XWayland can reject GetImage on the root even when individual
  // windows are readable. Composite only verified client rectangles, bottom
  // first. Unknown, missing and protected areas stay opaque.
  async function captureWindows(turn, usual, rect, cancelled) {
    const { width, height } = rect;
    if (!driver.captureWindow || width * height > 32 * 1024 * 1024) return null;
    const frame = { width, height, data: Buffer.alloc(width * height * 4, 0x2a) };
    const windows = await windowsWithMenus(turn);
    if (!windows || !sameStack(windows.filter(isListed), usual)) return null;
    let copied = false;
    for (const w of windows) {
      if (cancelled()) return null;
      const [area] = clippedMasks(frame, [w], rect);
      if (!area) continue;
      const { left, top, right, bottom } = area;
      const box = { x: left + rect.x, y: top + rect.y, width: right - left, height: bottom - top };
      const layer = deniedKind(w) || !w.programs.length || (!w.unmanaged && (!w.app || w.popup)) ? null
        : await readForTurn(turn, () => driver.captureWindow(w, box, cancelled)).catch(() => null);
      if (!layer || layer.data.length !== box.width * box.height * 4) {
        await blackOut(frame, [box], rect, cancelled);
        continue;
      }
      // A menu's shadow and rounded corners are see-through (32-bit, premultiplied).
      const seeThrough = w.unmanaged && layer.depth === 32;
      for (let row = 0; row < box.height; row++) {
        const offset = row * box.width * 4;
        if (seeThrough) {
          for (let from = offset, to = ((top + row) * width + left) * 4; from < offset + box.width * 4; from += 4, to += 4) {
            const behind = 255 - layer.data[from + 3];
            for (let i = 0; i < 3; i++) frame.data[to + i] = Math.min(255, layer.data[from + i] + Math.round(frame.data[to + i] * behind / 255));
          }
          continue;
        }
        layer.data.copy(frame.data, ((top + row) * width + left) * 4, offset, offset + box.width * 4);
      }
      copied = true;
    }
    if (!copied || cancelled()) return null;
    if (!sameStack(await windowsWithMenus(turn), windows)) return null;
    return frame;
  }

  // Watches one close-up for up to waitForChangeMs until its masked pixels differ from
  // the close-up Rem last received this turn. Returns the first changed image with
  // regionChanged, or timedOut and no image. Matching frames are never encoded.
  async function waitForRegion(turn, request) {
    const { current } = turn;
    const ms = request.waitForChangeMs;
    const baseline = current.lastImages.get(turn.imageKey);
    if (!baseline?.rect) throw new Error(NO_REGION_BASELINE);
    if (!turn.active() || current.paused) return interrupted(turn, {});
    // The deadline cancels a stalled read of this request only. A copy keeps
    // its cancellations, and any pointer problem, apart from the request's own.
    let expired = false;
    const poll = { ...turn, waits: new Set(), active: () => !expired && turn.active() };
    const cancelPoll = () => { for (const cancel of poll.waits) cancel(); };
    turn.waits.add(cancelPoll);
    const timer = setTimeout(() => { expired = true; cancelPoll(); }, ms);
    try {
      while (poll.active() && !current.paused) {
        const sample = await observe(poll, request, {}, 0, baseline);
        if (!poll.active() || current.paused) break;
        if (sample.unchanged) {
          if (await waitFor(poll, REGION_POLL_MS) === "interrupted") break;
          continue;
        }
        // An image means the pixels changed. Without one the reply explains why.
        if (!sample.image) return sample;
        return { ...sample, result: { ...sample.result, regionChanged: true, timedOut: false } };
      }
      if (!turn.active() || current.paused) {
        turn.pointerProblem = poll.pointerProblem;
        return interrupted(turn, {});
      }
      return { result: { regionChanged: false, timedOut: true } };
    } finally {
      clearTimeout(timer);
      turn.waits.delete(cancelPoll);
    }
  }

  // baseline, from waitForRegion, is the close-up Rem last received. A frame whose masked
  // pixels match it, or whose masks moved during capture, returns { unchanged: true }.
  async function observe(turn, request, outcome = {}, retries = 0, baseline = null) {
    const { driver } = turn;
    const { current, titleScan } = turn;
    const screenshot = request.screenshot !== false;
    // A paused action or region wait drops its observation. It mustn't replace the last image sent.
    const cancelled = () => !turn.active() || ((request.action === "act" || baseline) && current.paused);
    const screen = await readScreen(turn);
    if (!screen || cancelled()) return interrupted(turn, outcome);
    const view = screenshotSize(screen);
    const region = nativeRegion(screen, view, request);
    // readScreen replaces the screen on any resize, even back to the same size.
    if (baseline && (baseline.screen !== screen || !sameBounds(region, baseline.rect))) {
      throw new Error(NO_REGION_BASELINE);
    }
    const markVersion = overlay?.markVersion;
    if (screenshot && overlay) {
      // The display can still be clearing a mark when the caller disconnects.
      const hidden = await readForTurn(turn, () => overlay.hideMarks());
      if (hidden === null) return interrupted(turn, outcome);
    }
    if (cancelled()) return interrupted(turn, outcome);
    // Report the scan that settled a text-only title wait. Screenshots always
    // need a new scan for masking after the overlay has disappeared.
    if (!screenshot && titleScan && (!titleScan.windows || now() - titleScan.at > WATCH_MS)) {
      throw new Error("The title wait ended without a recent window scan.");
    }
    // A rectangular close-up also records the menus and tooltips X11 leaves out of the
    // window manager's list, for a later hover or scroll there (regionWindows). Only
    // that record sees them all: listing, masking and focus use the usual list.
    const rectangle = screenshot && region !== undefined && !request.focusedWindow;
    let stack = null;
    const scan = async () => {
      stack = await readWindows(turn, undefined, rectangle ? WITH_POPUPS : undefined);
      return stack && stack.filter(isListed);
    };
    let windows = !screenshot && titleScan ? titleScan.windows : await scan();
    if (!windows || cancelled()) return interrupted(turn, outcome);
    if (!screenshot && titleScan?.focused) {
      windows = windows.map((window) => window.id === titleScan.focused.id ? titleScan.focused : window);
    }
    const focused = permittedFocus(windows);
    let snapshot = null;
    // A region wait compares pixels only. Reading controls on every sample would slow it down.
    const readControls = !baseline && driver.controls && focused?.pid && (request.action === "observe" || request.action === "act");
    if (readControls) {
      snapshot = await readForTurn(turn, () => driver.controls(focused));
      if (cancelled()) return interrupted(turn, outcome);
    }
    if (snapshot || (readControls && screenshot)) {
      // Refresh masks and discard stale controls if the app or window changed
      // during the accessibility lookup.
      windows = await scan();
      if (!windows || cancelled()) return interrupted(turn, outcome);
      const latest = permittedFocus(windows);
      if (!sameFocusedWindow(latest, focused) || latest.title !== focused.title) snapshot = null;
    }
    const toShot = (value) => Math.round(value * view.scale);
    const scaledBounds = (rect) => ({ x: toShot(rect.x), y: toShot(rect.y), width: toShot(rect.width), height: toShot(rect.height) });
    for (const window of windows) {
      if (!deniedKind(window)) current.screenWarning ||= warningReason(window.title);
    }
    const shown = windows.filter((window) => !window.unmanaged && (!window.popup || window.width * window.height > 0));
    // A KDE app view lists its one window and covers, part of KDE's list.
    const names = nameWindows(current, shown, driver.kind === "wayland" ? "" : "x11");
    const listed = shown.map((window, index) => {
      const kind = deniedKind(window);
      return {
        ...(names[index] ? { window: names[index].ref } : {}),
        ...(names[index]?.fresh ? { new: true } : {}),
        app: kind ? KIND_NAMES[kind] : screenText(appLabel(window)),
        title: kind ? "(hidden)" : screenText(window.title),
        focused: window.focused || undefined,
        controllable: !kind,
        bounds: scaledBounds(window),
      };
    });
    const changed = changesSince(turn, shown, listed);
    // Limit only the reply. Capture, masking, handles and changes still use the whole stack.
    const focusedRow = request.focusedDetails ? shown.indexOf(permittedFocus(windows)) : -1;
    const replied = request.focusedDetails ? listed.filter((row, index) => index === focusedRow) : listed;
    const state = stateKey(turn, windows);
    const dragPoint = current.dragPoint;
    const expected = current.point;
    const pointer = await readPointer(turn);
    // A read overlapping Rem's own move can belong to either end of it.
    if (current.dragPoint === dragPoint && (!dragPoint || !current.acting)
      && current.point === expected && (!pointer || !answeringPrompt(current))) checkPointer(turn, pointer);
    if (!pointer && !cancelled()) turn.pointerProblem ||= POINTER_UNREAD;
    if (!pointer || cancelled()) return interrupted(turn, outcome);
    const result = {
      ...outcome,
      screen: view,
      // The last native pixel can round to the view's width or height.
      pointer: {
        x: Math.min(toShot(pointer.x), view.width - 1),
        y: Math.min(toShot(pointer.y), view.height - 1),
      },
      windows: replied.reverse(),
      state,
      ...(changed?.length ? { changed } : {}),
      paused: session?.paused || false,
      driver: driver.kind,
    };
    if (driver.kind === "xwayland") result.note = "This is a Wayland desktop: only apps running through XWayland show and respond. Others look empty.";
    if (driver.kind === "macos") result.note = MAC_NOTE;
    if (driver.kind === "windows") result.note = WINDOWS_NOTE;
    if (driver.kind === "wayland") {
      if (!inside({ ...screen, x: 0, y: 0 }, pointer.x, pointer.y)) delete result.pointer;
      result.note = "Coordinates are relative to this KDE app only. Keep waylandApp on subsequent actions.";
    }
    if (snapshot) result.controls = visibleControls(snapshot.controls, windows, screen, scaledBounds);
    const useful = !snapshot?.visual && !snapshot?.incomplete && result.controls?.some((control) => control.label);
    const imageRequested = request.screenshot === true || region !== undefined || request.focusedWindow || request.imageOnChange === true;
    if (!screenshot || (!imageRequested && useful)) return { result };
    // Another read can replace the screen, or the driver can report a resize
    // before the next read. Refresh the bounds and masks without replaying input.
    const resized = () => current.screen !== screen || driver.screenVersion !== screen.version;
    function retryCapture(target = "display") {
      if (retries >= MAX_CAPTURE_RETRIES) throw new Error(`The ${target} kept changing during the screenshot.`);
      return observe(turn, request, outcome, retries + 1, baseline);
    }
    if (resized()) return retryCapture();
    if (overlay?.markVersion !== markVersion) return retryCapture("teaching marks");
    const { rect, focus } = request.focusedWindow ? focusedRegion(screen, windows) : { rect: region };
    let image;
    // Built from each permitted window's own pixels, bottom first, by captureWindows.
    let composited = false;
    try {
      image = await readForTurn(turn, () => driver.capture(rect));
    } catch (error) {
      // A smaller display can put the old rectangle outside the screen.
      if (cancelled()) throw error;
      if (resized()) return retryCapture();
      // GetImage can return BadMatch even without a resize notification.
      // Retry the observation, never the input. Some XWayland servers cannot
      // supply root pixels at all. Keep the already redacted window list.
      if (error?.code === 8 && ["x11", "xwayland"].includes(driver.kind)) {
        if (retries < MAX_CAPTURE_RETRIES) return retryCapture();
        if (driver.kind === "xwayland") {
          image = await captureWindows(turn, windows, rect ?? { x: 0, y: 0, ...screen }, cancelled);
        }
        if (!image) {
          result.observationError = driver.kind === "xwayland"
            ? "XWayland refused the screenshot (X11 BadMatch). No stable app pixels were available. Try a focused window or a KDE app view."
            : "X11 refused the screenshot (BadMatch). Only window details are available. Check the display and try again.";
          return { result };
        }
        composited = true;
        result.capture = "XWayland windows only. Plain gray areas are windows Rem can't show, such as Raticode or a terminal, or native Wayland windows; they don't mean an app is still loading. Check the target before clicking.";
      } else throw error;
    }
    if (!image || cancelled()) return interrupted(turn, outcome);
    if (resized()) return retryCapture();
    if (overlay?.markVersion !== markVersion) return retryCapture("teaching marks");
    // A protected window can open or move while the picture is taken. A full view masks where
    // it was before and after; a close-up is taken again when they differ (below).
    const late = rect || composited ? [] : await readWindows(turn);
    if (!late || cancelled()) return interrupted(turn, outcome);
    if (resized()) return retryCapture();
    const restricted = [...windows, ...late].filter((window) => deniedKind(window));
    // A composited frame never holds a restricted window's pixels: captureWindows filled
    // each one in stacking order, under the permitted windows above it. Masking them again
    // would also cover a window above, as Raticode's own window behind Steam did, so the
    // app looked empty and Rem kept waiting for it to load.
    if (restricted.length && !composited) {
      const complete = await blackOut(image, restricted, rect, () => cancelled() || resized());
      if (!cancelled() && resized()) return retryCapture();
      if (!complete || cancelled()) return interrupted(turn, outcome);
    }
    const { width, height } = rect ? screenshotSize(image) : view;
    if (rect) {
      // The last row or column can cover less than one full-view pixel.
      const bounds = {
        x: rect.x * view.scale, y: rect.y * view.scale,
        width: rect.width * view.scale, height: rect.height * view.scale,
      };
      result.region = { ...bounds, scale: { x: width / bounds.width, y: height / bounds.height } };
    }
    const area = rect ? `${rect.x},${rect.y},${rect.width},${rect.height}` : "full";
    const hash = crypto.createHash("sha256")
      .update(`${area}:${image.width}x${image.height}:${width}x${height}:`);
    // Let Stop and pending input run between chunks of the same masked frame.
    for (let offset = 0; offset < image.data.length; offset += IMAGE_CHUNK_BYTES) {
      if (offset) {
        await yieldToEvents();
        if (cancelled()) return interrupted(turn, outcome);
        if (resized()) return retryCapture();
      }
      hash.update(image.data.subarray(offset, offset + IMAGE_CHUNK_BYTES));
    }
    const digest = hash.digest("hex");
    // Matching pixels need no further checks: nothing new is sent.
    if (baseline && baseline.digest === digest) return { unchanged: true };
    if (rect) {
      // Capture, masking and hashing can all yield while a dialog or a restricted
      // window changes. Neither window scan alone tells which pixels were restricted
      // during the capture, so a close-up whose masks differ is never sent.
      const latest = await readWindows(turn);
      if (!latest || cancelled()) return interrupted(turn, outcome);
      if (resized()) return retryCapture();
      if (focus && !sameFocusedWindow(permittedFocus(latest), focus)) return retryCapture("focused window");
      const latestRestricted = latest.filter((window) => deniedKind(window));
      if (maskChanged(image, rect, restricted, latestRestricted)) {
        // A region wait drops the frame and samples again.
        return baseline ? { unchanged: true } : retryCapture("restricted area");
      }
    }
    // readScreen replaces the screen on a size or version change, invalidating old references.
    const last = current.lastImages.get(turn.imageKey);
    // A rectangle's reference also stands for the focus and windows it showed.
    const regionWindows = rect && !focus ? stack ?? windows : null;
    const regionFocus = regionWindows && uniqueFocus(regionWindows);
    if (request.imageOnChange === true && request.screenshot === undefined && last?.screen === screen
        && last.digest === digest && sameFocusedWindow(last.focus, focus) && sameWindow(last.regionFocus, regionFocus)) {
      return { result: { ...result, imageUnchanged: true } };
    }
    const encoded = await encode(image, { width, height }, () => cancelled() || resized());
    if (cancelled()) return interrupted(turn, outcome);
    if (resized()) return retryCapture();
    if (!encoded?.data?.length) throw new Error("The screenshot encoder returned an empty image.");
    const metadata = { digest, screen };
    // What Rem saw, for a target lock it boxes in this picture (heldControls).
    if (!rect) current.lastFrame = { image, screen };
    if (rect) {
      result.regionRef = crypto.randomUUID();
      Object.assign(metadata, { regionRef: result.regionRef, rect, width, height, focus });
      if (regionWindows) {
        if (regionFocus) metadata.regionFocus = windowIdentity(regionFocus);
        // Keep the stacking order for any later pixel in this rectangle, for
        // hover and scroll. Don't keep titles.
        metadata.regionWindows = regionWindows.filter((window) =>
          window.x < rect.x + rect.width && window.x + window.width > rect.x
          && window.y < rect.y + rect.height && window.y + window.height > rect.y
        ).map(windowSnapshot);
      }
    }
    return { result, image: encoded, metadata };
  }

  async function gateAction(turn, requested, windows, tabHost) {
    const { current } = turn;
    if (requested.type === "wait") return { target: null };
    if (requested.type === "key" && turn.driver?.kind === "macos") {
      const combo = macDesktopShortcut(requested.keys);
      if (combo) return { refusal: `RT Computer Use doesn't press macOS system shortcuts such as ${combo}: they open Spotlight, switch apps, lock the Mac or take screenshots rather than act in the app. Use open_app for an installed app.` };
    }
    // The checks below read the keys as on Linux; the key sent is still the one requested.
    const action = policyAction(requested, turn.driver?.kind);
    if (action.type === "key") {
      const combo = desktopShortcut(action.keys);
      if (combo) return { refusal: `RT Computer Use doesn't press desktop-wide shortcuts such as ${combo}: they open launchers, terminals or the desktop rather than act in the app. Use open_app for an installed app.` };
    }
    const pointerAction = POINTER_ACTIONS.has(action.type);
    const touched = pointerAction ? pointerTargets(action, windows) : [turn.firefox || keyTarget(windows, current.point, turn.driver?.kind)];
    const [target] = touched;
    for (const window of touched) {
      const kind = deniedKind(window);
      if (kind) return { refusal: refusedApp(kind) };
    }
    const unseen = unseenTargetRefusal(turn.driver?.kind, action, windows, touched);
    if (unseen) return { refusal: unseen };
    if (!pointerAction) {
      const dialog = turn.driver?.target?.dialog || touched.some((window) => window?.dialog)
        || (target && await turn.driver?.isDialog?.(target.id) === true);
      // A browser's own Save dialog takes a full path; its address bar opens one.
      const check = (piece) => (touched.some(browserWindow) && (browserRefusal(piece) || (!dialog && localPathRefusal(piece))))
        || (dialog && fileDialogRefusal(piece));
      const before = typedBefore(current, target);
      const refusal = check(action) || (before && action.type === "type" && check({ ...action, text: before + action.text }));
      if (refusal) return { refusal };
      noteTyped(current, target, action, before);
    } else if (!["move", "scroll", "look"].includes(action.type)) current.typedRun = null;
    if (action.path) {
      const refusal = dragPathRefusal(action, windows, target);
      if (refusal) return { refusal };
    }
    // Refused before any question, so no OK is asked for input that can't go out.
    if (action.type === "look" || action.during) {
      const refusal = heldPointerRefusal(windows, current.point, target);
      if (refusal) return { refusal };
    }
    const labelOf = (window) => (window ? appLabel(window) : "the desktop");
    const app = labelOf(target);
    const needsAppApproval = action.type !== "move" && action.type !== "scroll" && action.type !== "look";
    let waitedForApp = false;
    if (needsAppApproval) {
      for (const name of new Set(touched.map(labelOf))) {
        if (current.approvedApps.has(name)) continue;
        const allowed = await ask(turn, "app", `Let Rem use ${name}?`, { app: name });
        // The grant can end as the answer arrives. Don't record approval
        // or ask about the second end of a drag in that case.
        if (!turn.active()) return {};
        if (allowed !== "allow") return { refusal: `The user didn't let Rem use ${name}. Don't try again; ask the user what to do instead.` };
        current.approvedApps.add(name);
        waitedForApp = true;
      }
    }
    // A paste asks every time, unless the clipboard still holds Rem's own copy.
    const paste = pasteKind(action);
    let waitedForPaste = false;
    if (paste && !(paste === "clipboard" && await clipboardHoldsCopy(turn))) {
      if (!turn.active()) return {};
      const allowed = await ask(turn, "action", `Rem wants to paste what you copied into ${app}`, { app });
      if (!turn.active()) return {};
      if (allowed !== "allow") {
        return { refusal: `The user didn't let Rem paste what they copied into ${app}, so no key or click was sent. Don't retry the paste; ask the user what to do instead.` };
      }
      waitedForPaste = true;
    }
    const reason = riskyReason(action);
    if (reason) {
      const allowed = await ask(turn, "action", `Rem wants to: ${reason}`, { app });
      if (allowed !== "allow") return { refusal: `The user declined "${reason}". Don't retry it.` };
    }
    if (tabHost) {
      // This takes the place of pressing Enter. Ask for each destination,
      // even when Enter was previously allowed. Firefox picks the window.
      if (!turn.active() || current.paused) return {};
      const allowed = await ask(turn, "action", `Open a new tab on ${tabHost} in regular Firefox? Firefox chooses the window.`, { app });
      if (allowed !== "allow") return { refusal: "The user declined the Firefox tab. Don't retry it." };
    } else if (!reason && pressesEnter(action) && !current.enterApps.has(app)) {
      // One OK covers Enter in this app until the session ends.
      const allowed = await ask(turn, "action", `Rem wants to press Enter in ${app}`, { app });
      if (allowed !== "allow") return { refusal: `The user didn't let Rem press Enter in ${app}, so nothing was sent. Don't retry it; ask the user what to do instead.` };
      if (turn.active()) current.enterApps.add(app);
    }
    // Everything a hold's during list would need an OK for is asked now, before any key
    // goes down, so a key is never held while a question waits.
    for (const item of action.during ?? []) {
      const nested = riskyReason(item);
      if (!nested || !turn.active()) continue;
      const allowed = await ask(turn, "action", `Rem wants to: ${nested}`, { app });
      if (allowed !== "allow") return { refusal: `The user declined "${nested}", so no key or click was sent. Don't retry it.` };
    }
    // One fresh scan after the last approval covers the whole drag.
    const recheckTargets = pointerAction && needsAppApproval && (waitedForApp || waitedForPaste || reason);
    return { target, touched, recheckTargets };
  }

  // The app approval can outlive the window. Never activate a replacement
  // or send Ctrl+T unless the window manager grants the request.
  async function activateFirefox(turn) {
    const { driver } = turn;
    const active = () => turn.active() && !turn.current.paused;
    const latest = await readWindows(turn);
    if (!latest || !active()) return "Rem could not verify Firefox before activation.";
    // A window picked by its handle stays the target among several Firefox windows.
    const still = turn.firefoxPinned ? latest.find(w => isFirefoxWindow(w) && sameWindow(w, turn.firefox)) : firefoxWindow(latest);
    if (!sameWindow(still, turn.firefox)) {
      return "The Firefox window changed during approval. Rem skipped the batch.";
    }
    if (firefoxFocused(latest, turn.firefox)) return "";
    await driver.requestActivation(turn.firefox.id, active);
    const result = await waitFor(turn, 1500, {
      checkWindows: list => firefoxFocused(list, turn.firefox) && "focused",
    });
    return result === "focused" ? "" : "Firefox didn't take focus. Ask the user to bring it to the front.";
  }

  // Right before a key or typing: the window that will get it must still be the one
  // the gate checked. A click earlier in the batch, or focus moving while Rem waited
  // for the user's OK, could otherwise send it to a terminal or another app.
  // `typed` is how much of a type action already went out, when focus moves mid-way.
  async function focusRefusal(turn, gated, typed = null) {
    const { current } = turn;
    const windows = await readWindows(turn);
    if (!windows || !turn.active()) return "Rem couldn't confirm the keyboard target, so nothing was sent.";
    if (turn.batchWindow && !sameFocusedWindow(permittedFocus(windows), turn.batchWindow)) {
      return typed?.sent ? `Rem typed ${typed.sent} of ${typed.total} characters. ${BATCH_TARGET_CHANGED}` : BATCH_TARGET_CHANGED;
    }
    if (!windows.some((window) => window.focused)) {
      if (!checkPointer(turn, await readPointer(turn))) {
        return typed?.sent
          ? `Rem couldn't confirm the keyboard target, so typing stopped after ${typed.sent} of ${typed.total} characters.`
          : "Rem couldn't confirm the keyboard target, so nothing was sent.";
      }
    }
    if (turn.firefox && !firefoxFocused(windows, turn.firefox)) {
      return typed?.sent
        ? `Firefox lost focus or changed. Rem stopped after typing ${typed.sent} of ${typed.total} characters.`
        : "Firefox lost focus or changed. Rem stopped before sending more input.";
    }
    const target = keyTarget(windows, current.point, turn.driver?.kind);
    const kind = deniedKind(target);
    const moved = kind || (target?.id ?? null) !== (gated?.id ?? null);
    if (!moved) return "";
    if (typed?.sent) {
      const to = kind ? KIND_NAMES[kind] : target ? appLabel(target) : "the desktop";
      return `Focus moved to ${to} while Rem was typing, so typing stopped after ${typed.sent} of ${typed.total} characters; the rest wasn't sent.${kind ? ` ${refusedApp(kind)}` : " Observe the screen before going on."}`;
    }
    if (kind) return refusedApp(kind);
    return `Focus moved to ${target ? appLabel(target) : "the desktop"} before Rem could type, so nothing was sent. Observe the screen and try again.`;
  }

  // A sameWindow batch's watch on the window that gets keys. Start it before the final
  // window scan so the scan also drains any X11 watch error. Keep a change latched even
  // if focus returns during keyboard mapping. Without a batch window it only follows
  // Stop and Pause. Only the X11 driver calls confirmFocus, before each chord.
  function watchKeyboard(turn) {
    const { driver } = turn;
    const target = turn.batchWindow;
    let lost = false;
    let watch;
    if (target && driver.watchPointerTarget) {
      try { watch = driver.watchPointerTarget(target.id); }
      catch { lost = true; } // The display disconnected before the scan.
    }
    const changed = () => {
      if (target && (watch?.changed || turn.current.screen.version !== driver.screenVersion)) lost = true;
      return lost;
    };
    const active = () => turn.active() && !turn.current.paused && !changed();
    const managed = target?.focusedByManager && typeof driver.activeWindowId === "function";
    const confirmFocus = target ? async (modifierHeld) => {
      if (!active()) return false;
      // Drain pending FocusOut events after a modifier, even if the window
      // manager still reports the old ID. Bound the wait while a key is down.
      const focused = await readForTurn(turn, async () => {
        if (modifierHeld || !managed) await watch?.sync();
        return active() && (!managed || await driver.activeWindowId() === target.id);
      }, WATCH_MS).catch(() => false);
      // An exec can replace the program without changing the PID or
      // generating any window event. Refresh it after the last X11 read.
      // (Windows' driver names each window's program itself.)
      const programs = driver.kind === "windows" ? target.programs : programNames(target.pid);
      if (!focused || (target.pid && deniedKind({ ...target, programs }))) lost = true;
      return active();
    } : undefined;
    return { active, confirmFocus, changed, stop: () => watch?.stop() };
  }

  async function sendKeyboardInput(driver, send) {
    keyboardPending = true;
    try {
      return await send();
    } catch (error) {
      // Layout refusals occur before a press. A driver error can leave a
      // modifier down even after the call and its session are gone.
      if (!(error instanceof KeyboardRefusal)) unconfirmedKeyboard = driver;
      throw error;
    } finally {
      keyboardPending = false;
    }
  }

  function failedAction(turn, done, type, typed, reason, errors) {
    if (session === turn.current) {
      if (typed?.sent) turn.current.steps += 1;
      log.write({ event: "refused", action: type });
    }
    let stopped = `Rem stopped during action ${done + 1} (${type}).`;
    if (typed) {
      stopped += ` ${INPUT_SYSTEM[turn.driver.kind] ?? "X11"} confirmed ${typed.sent} of ${typed.total} ${typed.total === 1 ? "character" : "characters"}.`;
    }
    if (reason) stopped += ` ${reason}`;
    stopped += " Rem skipped the rest of the batch.";
    const result = { done, stopped, ...errors };
    if (!turn.active()) result.stopped += ` ${stopReason(turn)}`;
    else if (turn.current.paused) result.paused = true;
    else result.stopped += " Call computer_observe to inspect the screen before retrying. Do not repeat confirmed input. Retry only what you can verify is missing.";
    return { result, skipObservation: true };
  }

  function keyboardFailure(turn, done, error, typed = null) {
    // A disconnected caller can't receive a partial result. Keep the driver
    // failure visible to the service even though the request was cancelled.
    if (turn.signal?.aborted) throw error;
    let reason = "Delivery of this key combination is uncertain.";
    if (typed) reason = error.uncertain === false ? "" : `Delivery of character ${typed.sent + 1} is uncertain.`;
    return failedAction(turn, done, typed ? "type" : "key", typed, reason, { driverError: screenText(error.message) });
  }

  function windowScanFailure(turn, done, type, error, typed = null) {
    if (turn.signal?.aborted) throw error;
    const observationError = screenText(error?.message ?? error) || "Could not read the window list.";
    return failedAction(turn, done, type, typed, "The window scan failed.", { observationError });
  }

  // Types a line or TYPE_PIECE characters at a time, checking the focus before each
  // piece. Returns how many characters went out and why it stopped ("" when it didn't).
  async function typeChecked(turn, text, gated, done) {
    const { driver } = turn;
    const { current } = turn;
    const total = [...text].length;
    let sent = 0;
    let lastTypedAt;
    // Remember a pause even if Resume arrives while the driver is still clearing a spare key.
    const typing = new AbortController();
    const cancel = () => typing.abort();
    const active = () => !typing.signal.aborted && turn.active();
    if (!turn.active() || current.paused) cancel();
    turn.waits.add(cancel);
    const guard = watchKeyboard(turn);
    try {
      // Resume during approval clears where the pointer is, even when the focused window
      // already tells us where typing will go. A pointer Rem can't read sends nothing.
      if (active() && !current.point && !checkPointer(turn, await readPointer(turn)) && active() && !current.paused) {
        return { sent, stopped: `${turn.pointerProblem} Rem typed 0 of ${total} ${total === 1 ? "character" : "characters"}.` };
      }
      for (const piece of typePieces(text)) {
        if (!active() || guard.changed()) break;
        let refusal;
        try {
          refusal = await focusRefusal(turn, gated, { sent, total });
        } catch (error) {
          return { failure: windowScanFailure(turn, done, "type", error, { sent, total }) };
        }
        if (!active() || guard.changed()) break;
        if (refusal) return { sent, lastTypedAt, stopped: refusal, targetChanged: Boolean(turn.batchWindow) };
        let count;
        try {
          count = await sendKeyboardInput(driver, () => driver.type(piece, typing.signal, guard.active, guard.confirmFocus));
        } catch (error) {
          if (!(error instanceof KeyboardRefusal)) {
            return { failure: keyboardFailure(turn, done, error, { sent: sent + (error.sent ?? 0), total }) };
          }
          sent += error.sent;
          if (error.sent) lastTypedAt = now();
          return { sent, lastTypedAt, stopped: rejectedAction(done, "type", error, { sent, total }) };
        }
        // A later focus check may take time and refuse the next piece.
        if (count) lastTypedAt = now();
        sent += count;
      }
      // A short type action can finish between two samples of the pointer.
      if (active()) checkPointer(turn, await readPointer(turn));
      const count = `${sent} of ${total} ${total === 1 ? "character" : "characters"}`;
      if (active() && !current.paused && guard.changed()) {
        const stopped = `Rem typed ${count}. ${BATCH_TARGET_CHANGED}`;
        return { sent, lastTypedAt, stopped, targetChanged: true, completed: sent === total };
      }
      if (active()) return { sent, lastTypedAt, stopped: "" };
      if (turn.active()) return { sent, paused: true, stopped: `Rem paused after typing ${count}.` };
      return { sent, stopped: `${stopReason(turn)} Rem typed ${count}.` };
    } finally {
      turn.waits.delete(cancel);
      guard.stop();
    }
  }

  async function releaseButton(turn, button) {
    const { driver } = turn;
    try {
      await driver.button(button, false);
      return "";
    } catch (error) {
      unconfirmedRelease = button;
      return `The driver couldn't confirm the button release. ${error.message}`;
    } finally {
      buttonPending = false;
    }
  }

  async function mouseChecked(turn, action, targets) {
    const { driver } = turn;
    const { current } = turn;
    const { type } = action;
    const closeUpDrag = type === "drag" && action.regionRef !== undefined;
    // A hover or scroll in a close-up: checked before the move and before each scroll step,
    // with any menu or tooltip over the pixel.
    const closeUpNavigation = navigatesCloseUp(action);
    // A sameWindow batch checks every move and press against the window it started in.
    const batch = turn.batchWindow !== undefined;
    const trackDrag = action.path || (batch && type === "drag");
    let button = { right_click: 3, middle_click: 2 }[type] ?? DRAG_BUTTONS[action.button] ?? 1;
    let total = CLICK_PRESSES[type] ?? 1;
    if (type === "scroll") {
      button = action.scrollButton;
      total = Math.min(Math.max(Math.round(Number(action.amount) || 3), 1), 25);
    }

    // Remember takeover even if Resume arrives before a driver call returns.
    let cancelled = false;
    const cancel = () => { cancelled = true; };
    const active = () => !cancelled && turn.active() && !current.paused;
    let targetChanged = false;
    let targetWatch;
    const validRegion = () => {
      if (action.regionRef === undefined) return true;
      if (targetWatch?.changed) {
        targetChanged = true;
        if (currentRegion(turn, action.regionRef)) current.lastImages.delete(turn.imageKey);
        return false;
      }
      return current.screen.version === driver.screenVersion && Boolean(currentRegion(turn, action.regionRef));
    };
    const errors = [];
    // Outside a close-up, the batch's watch stops input on a window change or resize.
    const batchChanged = () => {
      if (action.regionRef !== undefined || !targetWatch) return false;
      if (!targetWatch.changed && current.screen.version === driver.screenVersion) return false;
      targetChanged = true;
      if (!errors.includes(BATCH_TARGET_CHANGED)) errors.push(BATCH_TARGET_CHANGED);
      return true;
    };
    // The pointer at the point Rem checked. When it isn't, or can't be read, nothing is
    // pressed and the batch stops with why (POINTER_MOVED, POINTER_UNREAD); Rem isn't paused.
    const pointerAt = (point, exact, press = false) => {
      if (checkPointer(turn, point, { refresh: false, exact, press })) return true;
      const problem = turn.pointerProblem;
      turn.pointerProblem = "";
      if (problem && active() && !errors.includes(problem)) errors.push(problem);
      return false;
    };
    const canSend = () => active() && validRegion() && !batchChanged() && (!targetWatch?.moved
      || pointerAt(targetWatch.moved, targetWatch.exact));
    const checkTargets = async (exact) => {
      // Watch the approved window and stack before scanning, even for a
      // rectangle. Keep the same watch through both presses of a double-click
      // and every step of a scroll. A rectangle's hover or scroll also watches
      // the window that had keyboard focus in the close-up.
      const image = currentRegion(turn, action.regionRef);
      const focusId = batch ? turn.batchWindow?.id
        : closeUpNavigation && !image?.focus ? image?.regionFocus?.id : undefined;
      if (exact && !targetWatch) targetWatch = driver.watchPointerTarget?.(targets[0]?.id, exact, focusId);
      const options = closeUpNavigation ? WITH_POPUPS : GUARD_POPUPS;
      const raw = await readForTurn(turn, () => driver.windows(options), type === "drag" ? WATCH_MS : undefined);
      if (!active()) return;
      if (!raw) throw new Error("The window scan timed out.");
      const latest = await readPointer(turn);
      if (!active() || !pointerAt(latest, exact)) return;
      // Resolve program restrictions after the last asynchronous read.
      const windows = closeUpNavigation ? annotate(raw) : annotateListed(raw);
      if (focusedTargetChanged(turn, action.regionRef, windows, action)) {
        targetChanged = true;
        // A rectangle has no focused window to blame. Say what covers the pixel when that's why.
        errors.push((image && !image.focus && pointerRefusal(action, targets, windows)) || STALE_REGION);
        return;
      }
      const batchReason = batch ? targetRefusal(turn, windows, action) : "";
      if (batchReason) {
        targetChanged = true;
        errors.push(batchReason);
        return;
      }
      const refusal = pointerRefusal(action, targets, windows);
      if (refusal) {
        if (type !== "drag") targetChanged = true;
        errors.push(refusal);
      }
    };
    const samplePointer = async (before = "") => {
      if (!active()) return;
      const closeUp = before !== "" && action.regionRef !== undefined;
      if (!closeUp && !batch && action.path && (before === "press" || buttonPending)) {
        try {
          await checkTargets();
        } catch (error) {
          errors.push(`Rem couldn't check the drag path. ${error.message}`);
        }
        return;
      }
      const approvedPoint = (closeUp || batch) && before === "press" ? action : null;
      const point = await readPointer(turn);
      if (!active() || !pointerAt(point, approvedPoint, before === "press" && type !== "move")) return;
      // A hover can open a tooltip over the pixel. Once the move lands there's no press to guard.
      if (!before || (!closeUp && !batch) || (type === "move" && before === "press")) return;
      // Keep a snapshot independent of live pointer updates during the reads.
      const exact = { x: point.x, y: point.y };
      try {
        if (closeUp) {
          // Check for a resize during the pointer read, then for takeover during
          // the geometry read. Even one pixel can redirect an approved press.
          const timeout = buttonPending ? WATCH_MS : undefined;
          if (!await readScreen(turn, timeout) || !validRegion()) {
            errors.push(STALE_REGION);
            return;
          }
          if (!active()) return;
          const confirmed = await readPointer(turn);
          if (!active() || !pointerAt(confirmed, exact)) return;
        }
        const focus = currentRegion(turn, action.regionRef)?.focus;
        if (batch || focus || closeUpDrag || closeUpNavigation || before === "press") await checkTargets(exact);
      } catch (error) {
        errors.push(`Rem couldn't check the ${closeUp ? "close-up" : "batch target"}. ${error.message}`);
      }
    };
    const moveTo = async (x, y) => {
      await samplePointer("move");
      if (!canSend() || errors.length) return false;
      // A KDE app view's overlay can't follow its window. On macOS the origin is only where a
      // display left of or above the main one puts the desktop's top left.
      if (!driver.origin) overlay?.mark({ kind: "pointer", x, y });
      else if (driver.kind === "macos") overlay?.mark({ kind: "pointer", x: x + driver.origin.x, y: y + driver.origin.y });
      if (!canSend()) return false;
      // Ignore our own motion, but keep watching while a button is down.
      current.acting = true;
      try {
        // A move sent before revocation still changes the shared pointer.
        const expected = current.point;
        const moved = (point) => {
          if (session === current && !current.paused && current.point === expected) current.point = point;
          if (trackDrag && active()) current.dragPoint = point;
        };
        // The user's hand counts from here for the next press (checkPointer).
        current.userMotion = 0;
        try {
          if (await driver.move(x, y, canSend) === false) return false;
        } catch (error) {
          // A KDE drag that stopped part way reports where its checked steps left the pointer.
          if (Number.isFinite(error?.pointer?.x) && Number.isFinite(error.pointer.y)) moved({ x: error.pointer.x, y: error.pointer.y });
          throw error;
        }
        moved({ x, y });
        return true;
      } finally {
        current.acting = false;
        targetWatch?.stop();
        targetWatch = undefined;
      }
    };

    // A pointer ring replaces any teaching mark. Keep the bar off both
    // approved endpoints until the driver finishes the matching release.
    const restoreBar = overlay?.protectPointer?.(action);
    if (trackDrag && current.point) current.dragPoint = { ...current.point };
    turn.waits.add(cancel);
    try {
      let moved;
      try {
        moved = await moveTo(action.x, action.y);
      } catch (error) {
        return { moved: false, interrupted: !active(), stopped: `The driver couldn't confirm the pointer move. ${error.message}` };
      }
      if (!moved && active() && (errors.length || !validRegion())) return { moved, targetChanged, stopped: errors[0] || STALE_REGION };
      if (!moved) return { moved, interrupted: true, stopped: "Rem sent no mouse input." };
      await samplePointer("press");
      let sent = 0;
      const moves = type === "drag" ? dragMoves(action) : [];
      let confirmedMoves = 0;
      while (sent < total && active() && !errors.length) {
        // Check the watch too: the pointer may have left the pixel and come back between steps.
        if (!canSend()) {
          if (active() && !errors.length) errors.push(STALE_REGION);
          break;
        }
        // X11 can fail to acknowledge a press it already sent. Always try
        // the matching release, including after Stop or a failed drag.
        buttonPending = true;
        try {
          if (await driver.button(button, true, canSend) === false) {
            buttonPending = false;
            if (!validRegion()) errors.push(STALE_REGION);
            else if (active() && !errors.length) errors.push("The driver declined the button press.");
            break;
          }
          sent += 1;
          // A drag needs a new watch at each confirmed pointer position.
          if (moves.length && targetWatch) {
            targetWatch.stop();
            targetWatch = undefined;
          }
          // Frame-based editors can coalesce the entire stroke into a dot
          // if motion and release arrive in the same render frame.
          for (const point of moves) {
            if (driver.dragInterval && await waitFor(turn, driver.dragInterval) === "interrupted") break;
            if (!active() || errors.length) break;
            if (!await moveTo(point.x, point.y)) {
              if (active() && !errors.length) errors.push(validRegion() ? "The driver declined the drag move." : STALE_REGION);
              break;
            }
            confirmedMoves += 1;
          }
          if (confirmedMoves && driver.dragInterval && active()) await waitFor(turn, driver.dragInterval);
        } catch (error) {
          const event = moves.length && sent ? (action.path ? "drag move" : "destination move") : "button press";
          errors.push(`The driver couldn't confirm the ${event}. ${error.message}`);
        } finally {
          if (buttonPending) {
            const releaseError = await releaseButton(turn, button);
            if (releaseError) errors.push(releaseError);
          }
        }
        // Check the pixel again before the second and third press of a multi-click,
        // and before each later step of a close-up scroll.
        const nextPress = (type !== "scroll" || closeUpNavigation || batch) && sent < total && !errors.length;
        await samplePointer(nextPress ? "press" : "");
      }
      if (active() && !errors.length) return null;
      let stopped;
      if (action.path) {
        stopped = `Rem confirmed ${confirmedMoves} of ${moves.length} drag moves after the start.`;
      } else if (type === "drag") {
        if (errors.length && !confirmedMoves) stopped = sent ? "Rem pressed the drag button." : "Rem moved to the start of the drag.";
        else if (!sent) stopped = "Rem moved to the start of the drag without pressing the button.";
        else stopped = confirmedMoves ? "Rem sent the drag to its destination." : "The drag stopped before Rem moved to the destination.";
      } else if (type === "move") stopped = "Rem sent the pointer move.";
      else {
        const unit = type === "scroll" ? "scroll step" : "click";
        stopped = `Rem confirmed ${sent} of ${total} ${unit}${total === 1 ? "" : "s"}.`;
      }
      return { moved, targetChanged, interrupted: !active(), stopped: [stopped, ...errors].join(" ") };
    } finally {
      targetWatch?.stop();
      if (trackDrag) current.dragPoint = null;
      turn.waits.delete(cancel);
      restoreBar?.();
    }
  }

  // A key hold, or a look on its own: work (optional) runs beside a watch of the window that
  // gets the input. The watch ends after ms, or with the work when endWithWork, and early
  // on Stop, takeover, a focus change or a failure of the work. The work then gets
  // HOLD_GRACE_MS to finish its step and let go of its button. Whatever the work does, even
  // hang, this returns within ms + HOLD_GRACE_MS, so held keys come up.
  // Returns { ended, outcome }: ended is "timeout", "done", "failed", "focus_changed",
  // "interrupted" or { error } for a failed window scan; outcome is what the work returned,
  // { failed, error } when it threw, or { hung: true }.
  async function whileWatched(turn, ms, gated, work, { endWithWork = false } = {}) {
    const { current } = turn;
    const ends = {};
    let open = true;
    let grace;
    const moved = (list) => {
      const target = keyTarget(list, current.point, turn.driver?.kind);
      return Boolean(deniedKind(target)) || (target?.id ?? null) !== (gated?.id ?? null);
    };
    current.holding = true;
    try {
      const watching = waitFor(turn, ms, { checkWindows: (list) => moved(list) && "focus_changed", ends })
        .catch((error) => ({ error }));
      const running = Promise.resolve()
        .then(() => work?.(() => open) ?? null)
        .catch((error) => ({ failed: true, error }))
        .then((outcome) => {
          if (outcome?.failed) ends.finish?.("failed");
          else if (endWithWork) ends.finish?.("done");
          return outcome;
        });
      const ended = await watching;
      open = false;
      const late = new Promise((resolve) => { grace = setTimeout(resolve, HOLD_GRACE_MS, { hung: true }); });
      return { ended, outcome: await Promise.race([running, late]) };
    } finally {
      clearTimeout(grace);
      current.holding = false;
    }
  }

  // A key hold's during list, in order, while open() says the hold lasts. Returns how many
  // items finished, how many sent input, and why it stopped early if it did.
  async function runDuring(turn, items, gated, windows, open) {
    const { current } = turn;
    const live = () => open() && turn.active() && !current.paused;
    let done = 0;
    let started = 0;
    for (const item of items) {
      if (!live()) break;
      const outcome = item.type === "look"
        ? await lookChecked(turn, item, gated, windows, live)
        : await pressHere(turn, item, gated, windows, live);
      if (outcome.sent) started += 1;
      if (outcome.failed) return { ...outcome, done, started };
      if (!outcome.complete) return { done, started, stopped: outcome.stopped || "" };
      done += 1;
    }
    return { done, started, stopped: "" };
  }

  // The pointer is still over the window that was checked, or why Rem stops.
  function pointerStillIn(windows, point, gated, doing) {
    if (!point) return `Rem couldn't read the pointer, so it stopped ${doing}.`;
    const under = windowAt(windows, point.x, point.y);
    if (!deniedKind(under) && sameWindow(under, gated)) return "";
    return `The pointer left ${gated ? appLabel(gated) : "the window"}, so Rem stopped ${doing}.`;
  }

  // A look: relative steps LOOK_STEP_MS apart that add up to dx and dy. A game keeps the
  // pointer inside its window; in any other app the pointer moves and must stay over the
  // window that was checked. Rem's steps must show up as its own input, or Rem couldn't
  // tell when the user takes the mouse, so it stops after LOOK_UNCONFIRMED_STEPS without.
  async function lookChecked(turn, look, gated, windows, live) {
    const { current, driver } = turn;
    const devices = current.devices;
    const started = now();
    let sent = 0;
    let confirmed = false;
    for (const [index, step] of lookSteps(look).entries()) {
      if (!live()) return { sent, complete: false };
      if (step.dx || step.dy) {
        const before = devices.own;
        if (await driver.moveBy(step.dx, step.dy, live) === false) return { sent, complete: false };
        sent += 1;
        if (!confirmed) {
          confirmed = await seenOwn(devices, before);
          if (!live()) return { sent, complete: false };
          if (!confirmed && sent >= LOOK_UNCONFIRMED_STEPS) return { sent, complete: false, stopped: NO_INPUT_DEVICES };
        }
        const point = await readPointer(turn);
        if (!live()) return { sent, complete: false };
        if (point) current.point = point;
        const stopped = pointerStillIn(windows, point, gated, "looking around");
        if (stopped) return { sent, complete: false, stopped };
      }
      const wait = started + (index + 1) * LOOK_STEP_MS - now();
      if (wait > 0 && await waitFor(turn, wait) === "interrupted") return { sent, complete: false };
    }
    return { sent, complete: true };
  }

  // A click, right_click or scroll from a during list, where the pointer is, over the window
  // that gets the keys. Its button always comes up before the hold's keys do.
  async function pressHere(turn, item, gated, windows, live) {
    const { current, driver } = turn;
    const point = await readPointer(turn);
    if (!live()) return { sent: 0, complete: false };
    if (point) current.point = point;
    const doing = item.type === "scroll" ? "scrolling" : "clicking";
    const stopped = pointerStillIn(windows, point, gated, doing);
    if (stopped) return { sent: 0, complete: false, stopped };
    const button = item.type === "scroll" ? item.scrollButton : item.type === "right_click" ? 3 : 1;
    const total = item.type === "scroll" ? item.amount : 1;
    let sent = 0;
    while (sent < total && live()) {
      let failure;
      let declined = false;
      buttonPending = true;
      try {
        declined = await driver.button(button, true, live) === false;
        if (declined) buttonPending = false;
        else sent += 1;
      } catch (error) {
        failure = error;
      }
      if (buttonPending) {
        const releaseError = await releaseButton(turn, button);
        if (releaseError) failure ??= new Error(releaseError);
      }
      if (failure) return { sent, complete: false, failed: true, error: failure };
      if (declined) break;
    }
    return { sent, complete: sent === total };
  }

  // The app's own windows on X11 and, on KDE, across the desktop. Null when the read was
  // cancelled. Restricted apps never match, so their titles are never read here.
  async function appWindows(turn, app) {
    const windows = await readWindows(turn);
    if (!windows) return null;
    const found = windows.filter(w => !w.popup && matchesApp(w, app) && !deniedKind(w));
    if (!driver.desktopWindows) return found;
    const list = await readDesktopWindows(turn);
    if (!list) return null;
    return [...found, ...list.windows.filter(w => !w.popup && matchesApp(w, app) && !deniedKind(w))];
  }

  // A fingerprint of the pixels in the app's largest X11 window, or "" when the driver
  // can't read one window's pixels. Only the fingerprint is kept; no pixels leave here.
  // The read never redirects the window, so a fullscreen game isn't disturbed.
  async function appPixels(turn, windows) {
    const { driver } = turn;
    if (!driver.captureWindow) return "";
    const screen = turn.current.screen;
    const [target] = windows.filter(w => !w.desktopBounds && !w.hidden && w.id != null
      && Number.isFinite(w.x) && Number.isFinite(w.y) && w.width > 0 && w.height > 0)
      .sort((a, b) => b.width * b.height - a.width * a.height);
    if (!target) return "";
    const left = Math.max(0, target.x);
    const top = Math.max(0, target.y);
    const right = screen ? Math.min(screen.width, target.x + target.width) : target.x + target.width;
    const bottom = screen ? Math.min(screen.height, target.y + target.height) : target.y + target.height;
    if (right <= left || bottom <= top) return "";
    const box = { x: left, y: top, width: right - left, height: bottom - top };
    const frame = await readForTurn(turn, () => driver.captureWindow(target, box, () => !turn.active(), { redirect: false }))
      .catch(() => null);
    if (!frame?.data || frame.data.length !== box.width * box.height * 4) return "";
    return `${target.id}:${pixelPrint({ data: frame.data, width: box.width, height: box.height })}`;
  }

  // Wait while an app opens, updates or loads (computer-patience.cjs). Ends early when a
  // window of the app opens, closes, or changes its title or size, and, where the driver
  // can read the app's pixels, once its window has shown the same pixels for
  // APP_SETTLE_MS: it has finished drawing and looks ready. The bar shows how long Rem
  // has waited for the app. Stop, takeover and the end of the turn's access end the
  // wait at the next poll or sooner; the session's patience for one app runs out after
  // APP_PATIENCE_MS. With fromNothing the app had no window before, as when open_app
  // launched it, so any window counts, even one open before the first read.
  // The session also remembers when each app last changed, so a stalled app stops the
  // waiting after APP_STALL_MS even across waits (see waitForAppAction).
  async function waitForApp(turn, app, ms, { fromNothing = false } = {}) {
    const { current } = turn;
    const pollMs = limits.appPollMs ?? APP_POLL_MS;
    const patience = current.patience ??= new Map();
    const quiet = current.appQuiet ??= new Map();
    const key = String(app.id || app.name).toLowerCase();
    const name = screenText(app.name).slice(0, 80);
    const spent = patience.get(key) || 0;
    const allowed = Math.min(ms, APP_PATIENCE_MS - spent);
    const start = now();
    const report = { waited: 0, appChanged: false };
    // What the app looked like when Rem last checked it, and since when it hasn't changed.
    let seen = quiet.get(key);
    let lastChange = start;
    const settle = () => {
      const waited = Math.min(now() - start, allowed);
      patience.set(key, spent + waited);
      report.waited = Math.round(waited / 1000);
      report.patienceLeft = Math.max(0, Math.round((APP_PATIENCE_MS - spent - waited) / 1000));
      return report;
    };
    if (allowed <= 0) return { exhausted: true, report: settle(), spent };
    const before = await appWindows(turn, app);
    if (!before || !turn.active() || current.paused) return { interrupted: true, report: settle() };
    const beforeKey = appWindowsKey(fromNothing ? [] : before);
    let windows = before;
    let pixels = before.length ? await appPixels(turn, before) : "";
    if (!turn.active() || current.paused) return { interrupted: true, report: settle() };
    const sameAsSeen = seen && seen.windows === appWindowsKey(before) && seen.pixels === pixels;
    if (sameAsSeen) lastChange = seen.since;
    const remember = () => {
      quiet.set(key, { windows: appWindowsKey(windows), pixels, since: lastChange });
      report.unchanged = Math.max(0, Math.round((now() - lastChange) / 1000));
    };
    for (;;) {
      if (appWindowsKey(windows) !== beforeKey) {
        report.appChanged = true;
        lastChange = now();
        break;
      }
      const elapsed = now() - start;
      // A still window with readable pixels has finished drawing: Rem looks at it now.
      if (pixels && windows.length && elapsed >= APP_SETTLE_MS && now() - Math.max(lastChange, start) >= APP_SETTLE_MS) {
        report.settled = true;
        break;
      }
      const text = waitingStatus(name, { waitedMs: spent + elapsed, windows: windows.length, progress: titleProgress(windows) });
      turn.actionStatus = text;
      if (!pending.size) show(text, { turn });
      if (elapsed >= allowed) break;
      // A window that hasn't changed for APP_STALL_MS ends the wait; waiting won't help.
      if (windows.length && now() - lastChange >= APP_STALL_MS) break;
      if (await waitFor(turn, Math.min(pollMs, allowed - elapsed)) === "interrupted") return { interrupted: true, report: settle() };
      const latest = await appWindows(turn, app);
      if (!latest || !turn.active() || current.paused) return { interrupted: true, report: settle() };
      windows = latest;
      if (pixels && windows.length) {
        const next = await appPixels(turn, windows);
        if (!turn.active() || current.paused) return { interrupted: true, report: settle() };
        if (next && next !== pixels) {
          // A spinner or an update bar is moving: the app is still busy.
          lastChange = now();
          report.contentChanged = true;
        }
        pixels = next;
      }
    }
    settle();
    remember();
    report.appWindows = windows.length;
    const progress = titleProgress(windows);
    if (progress) report.progress = progress;
    const stalled = !report.appChanged && windows.length > 0 && now() - lastChange >= APP_STALL_MS;
    return { report, stalled, exhausted: !report.appChanged && spent + now() - start >= APP_PATIENCE_MS };
  }

  // What Rem hears when its patience with an app has run out.
  function patienceSpent(name) {
    return `Rem has waited ${elapsedLabel(APP_PATIENCE_MS)} for ${name}, the most it waits for one app. `
      + "Tell the user what the screen shows, such as an update still running, and that they can ask again once it's ready. "
      + "Don't open it again or close it.";
  }

  // What Rem hears when an app with a window stopped changing for minutes.
  function stallReached(name, unchanged) {
    return `Nothing in ${name}'s windows changed for ${elapsedLabel(unchanged * 1000)}, so Rem stopped waiting for it: waiting longer won't help. `
      + "Look at the screen now. If it shows what the user's instruction needs, go on with the instruction. "
      + "If an image looks plain gray or empty, observe again with focusedWindow, or with waylandApp for a native app, before deciding. "
      + "Otherwise tell the user what the screen shows. Don't open the app again or close it.";
  }

  // A wait action with until="app_ready", alone in its batch: keep waiting for a slow app.
  async function waitForAppAction(turn, action) {
    const { current } = turn;
    if (current.paused) return interrupted(turn, {});
    if (current.steps >= current.stepLimit) return actionLimitReached(turn);
    const refuse = stopped => ({ result: { done: 0, stopped }, skipObservation: true });
    if (typeof action.app !== "string" || !action.app.trim()) return refuse('Give app, the name or desktop ID of the app to wait for, with until="app_ready".');
    const entries = apps.find(action.app, true);
    if (entries.length > 1) return refuse("Several installed apps match. Use findApp and specify the exact desktop ID.");
    const app = entries[0] || { name: action.app.trim().slice(0, 160) };
    const kind = deniedKind({ app: app.name, appInstance: app.startupClass, desktopFile: app.id, programs: [app.program] });
    if (kind) return refuse(refusedApp(kind));
    const seconds = Math.min(Math.max(Number(action.seconds) || APP_WAIT_SECONDS, 1), APP_WAIT_SECONDS);
    // Where the pointer is now, so moving the mouse during the wait reads as a takeover.
    if (!checkPointer(turn, await readPointer(turn))) return interrupted(turn, {});
    current.steps++;
    const name = screenText(app.name).slice(0, 80);
    const { report, interrupted: stoppedEarly, exhausted, stalled } = await waitForApp(turn, app, seconds * 1000);
    if (stoppedEarly) return interrupted(turn, { done: 0 });
    log.write({ event: "action", action: "app-wait", outcome: exhausted ? "patience" : stalled ? "stalled"
      : report.appChanged ? "changed" : report.settled ? "settled" : "waiting", waited: report.waited });
    if (exhausted) {
      show(`Rem stopped waiting for ${name} after ${elapsedLabel(APP_PATIENCE_MS)}.`, { turn });
      return { result: { done: 1, ...report, stopped: patienceSpent(name) } };
    }
    if (stalled) {
      show(`Rem stopped waiting: ${name} unchanged for ${elapsedLabel(report.unchanged * 1000)}.`, { turn });
      return { result: { done: 1, ...report, stopped: stallReached(name, report.unchanged) } };
    }
    show(report.appChanged ? `${name} changed. Rem is checking it.`
      : report.settled ? `${name} looks ready. Rem is checking it.` : `${name} is still busy.`, { turn });
    const onlyNeeded = "Wait only for what the user's instruction needs: an update or download for something else, news or a notification doesn't block it.";
    const message = report.appChanged
      ? `A window of ${name} opened, closed or changed. Check the screen. If it shows the window the instruction needs, go on with it. Wait again the same way only if it still shows an update, install, splash or loading screen in the way. ${onlyNeeded} Don't open it again or close it.`
      : report.settled
        ? `${name}'s window is open and stopped changing, so it has finished drawing and looks ready. Go on with the user's instruction using what the screen shows. Wait again only if the screenshot clearly shows a splash, update or loading screen in the way. ${onlyNeeded}`
        : `${name}'s windows didn't change in ${report.waited} seconds${report.contentChanged ? ", but its pixels did, so something in it is moving" : ""}. Check the screen: if it shows what the instruction needs, go on. Wait again the same way only if it shows progress in the way, such as an update bar, a splash screen or a loading spinner, or no window yet. ${onlyNeeded} You can wait about ${Math.ceil(report.patienceLeft / 60)} more minutes for it.`;
    return { result: { done: 1, ...report, message } };
  }

  // After open_app launched an installed app, wait for its first window, so a slow start
  // or an update screen isn't mistaken for a failure.
  async function afterLaunch(turn, request, outcome) {
    const [app] = apps.find(request.actions[0].app, true);
    if (!app) return outcome;
    const name = screenText(app.name).slice(0, 80);
    const { report, interrupted: stoppedEarly } = await waitForApp(turn, app, LAUNCH_WAIT_MS, { fromNothing: true });
    if (stoppedEarly) return interrupted(turn, outcome.result);
    const opened = report.appChanged && report.appWindows > 0;
    show(opened ? `${name} opened a window.` : `${name} is still starting.`, { turn });
    return { result: { ...outcome.result, appWindow: opened, waited: report.waited,
      ...(report.progress ? { progress: report.progress } : {}),
      message: opened
        ? `${name} opened a window. Check the screen: if it shows what the user's instruction needs, go on. If a splash, update or loading screen is in the way, use a wait with until="app_ready" and app="${name}" instead of giving up.`
        : `${name} hasn't shown a window yet. Apps can take minutes to start, especially while they update. Wait with {"type":"wait","until":"app_ready","app":"${name}","seconds":${APP_WAIT_SECONDS}} and check again. Don't open it again.` } };
  }

  async function desktopFirefox(turn, timeout) {
    const list = await readDesktopWindows(turn, timeout);
    if (!list || list.omitted) return null;
    const candidates = list.windows.filter(firefoxClass);
    if (candidates.length !== 1) return null;
    const [target] = candidates;
    // The first name is the executable. A matching comm alone is insufficient.
    if (target.hidden || target.popup || deniedKind(target) || !firefoxProgram(target.programs[0])) return null;
    return target;
  }

  async function openDesktopTab(turn, screen, actions) {
    const { current } = turn;
    const active = () => turn.active() && !current.paused;
    function status(text) {
      if (!active()) return;
      turn.actionStatus = text;
      if (!pending.size) show(text, { turn });
    }
    function refuse(stopped, text = "Rem skipped the Firefox tab.") {
      status(text);
      return { result: { done: 0, stopped } };
    }
    const target = await desktopFirefox(turn);
    if (!active()) return interrupted(turn, {});
    if (!target) return refuse("KDE couldn't verify a single available Firefox window. If several are open, pass window with the handle of the one to use from desktopWindows. Focusing a native Wayland window won't enable X11 input.");
    const url = tabDestination(actions);
    if (!url) return refuse("KDE app input is unavailable. The separate new-tab request requires a complete HTTPS destination.");
    for (const action of actions) prepareAction(turn, screen, { ...action });
    if (current.steps + actions.length > current.stepLimit) return refuse("The Firefox batch exceeds the remaining action limit set in Settings.");
    const owner = await readForTurn(turn, () => driver.firefoxOwner(target.pid));
    if (!active()) return interrupted(turn, {});
    if (!owner) return refuse("Firefox is running, but Rem couldn't verify its regular desktop connection.");
    turn.firefox = target;
    for (const [index, action] of actions.entries()) {
      const gate = await gateAction(turn, action, [], index === 3 ? url.host : undefined);
      if (!active()) return interrupted(turn, {});
      if (gate.refusal) return refuse(gate.refusal);
    }

    status("Rem is checking Firefox.");
    const latest = await desktopFirefox(turn);
    if (!active()) return interrupted(turn, {});
    const changed = () => refuse("The Firefox window or connection changed during approval. No tab was requested.",
      "Firefox changed. No tab requested.");
    if (!sameWindow(latest, target)) return changed();
    // Keep takeover sticky across the final bus lookup, even after Resume.
    let cancelled = false;
    const cancel = () => { cancelled = true; };
    turn.waits.add(cancel);
    try {
      const sent = await driver.openFirefoxTab(target.pid, owner, url, async () => {
        if (cancelled || !active()) return false;
        const point = await readPointer(turn);
        if (cancelled || !checkPointer(turn, point)) return false;
        current.steps += 4;
        log.write({ event: "action", action: "firefox-tab" });
        return true;
      });
      if (!sent) return cancelled || !active() ? interrupted(turn, {}) : changed();
    } catch {
      return refuse("Firefox didn't confirm delivery. Inspect the window. Do not repeat the request.",
        "Firefox didn't confirm the request.");
    } finally {
      turn.waits.delete(cancel);
    }
    status("Firefox received the tab request.");
    const result = { done: 4, message: "Firefox received the new-tab request. Verify the page in desktopWindows before reporting success." };
    const wait = actions[4];
    if (!wait || !active()) return { result };
    const ms = Math.min(Math.max(Number(wait.seconds) || 1, 0), MAX_WAIT_SECONDS) * 1000;
    const deadline = now() + ms;
    if (wait.until === "title_contains") {
      result.titleMatched = false;
      do {
        const remaining = deadline - now();
        if (remaining <= 0) break;
        const window = await desktopFirefox(turn, remaining);
        if (!active()) return interrupted(turn, result);
        if (now() >= deadline) break;
        if (!sameWindow(window, target)) return { result: { ...result, stopped: "Rem lost the Firefox window after requesting the tab." } };
        if (window.title !== latest.title && window.title.includes(wait.title)) {
          result.titleMatched = true;
          break;
        }
        if (await waitFor(turn, Math.min(WATCH_MS, deadline - now())) === "interrupted") return interrupted(turn, result);
      } while (now() < deadline);
    } else if (await waitFor(turn, ms) === "interrupted") return interrupted(turn, result);
    current.steps++;
    result.done++;
    if (wait.until === "title_contains") {
      status(result.titleMatched ? "Firefox title matched." : "Firefox title didn't match in time.");
    }
    return { result };
  }

  async function openApp(turn, action) {
    const { current } = turn;
    const active = () => turn.active() && !current.paused;
    const refuse = stopped => ({ result: { done: 0, stopped }, skipObservation: true });
    if (current.steps >= current.stepLimit) return actionLimitReached(turn);
    const handle = action.window;
    const kindOfHandle = handle === undefined ? "" : handleKind(current, handle);
    if (kindOfHandle === "kde" && !driver.desktopWindows) return refuse("KDE's window list is unavailable here. Use a window from windows.");
    if (!handle && (typeof action.app !== "string" || !action.app.trim())) return refuse("Give an installed app name or desktop ID.");
    if (handle && action.app !== undefined && (typeof action.app !== "string" || !action.app.trim())) return refuse("Give an installed app name or desktop ID.");
    const entries = action.app ? apps.find(action.app, true) : [];
    if (entries.length > 1) return refuse("Several installed apps match. Use findApp and specify the exact desktop ID.");
    const app = entries[0] || { name: action.app };
    const kind = action.app ? deniedKind({ app: app.name, appInstance: app.startupClass, desktopFile: app.id,
      programs: [app.program] }) : "";
    if (kind) return refuse(refusedApp(kind));
    if (app.shellLaunch && !handle) {
      return refuse("This app's launcher runs a shell or a script interpreter, so Rem can't tell what it would run. Ask the user to open it.");
    }

    // One window picked by its handle: never a launch, and never another window of the app.
    async function chosen() {
      const list = kindOfHandle === "x11" ? await readWindows(turn) : (await readDesktopWindows(turn))?.windows;
      const window = windowByHandle(current, list, handle);
      if (!window || window.popup || (action.app && !matchesApp(window, app))) return { gone: true };
      return { target: window, native: kindOfHandle === "kde" };
    }

    async function running() {
      if (handle) return chosen();
      const windows = await readWindows(turn);
      const x = windows?.filter(w => !w.popup && matchesApp(w, app)) || [];
      const focused = x.find(w => w.focused);
      if (x.length) return { target: focused || x[0], multiple: !focused && x.length > 1, matches: x };
      if (!driver.desktopWindows) return {};
      const list = await readDesktopWindows(turn);
      const kde = list?.windows.filter(w => !w.popup && matchesApp(w, app)) || [];
      return { target: kde[0], native: true, multiple: kde.length > 1 || (kde.length && list.omitted), matches: kde };
    }
    const { target, native, multiple, matches, gone } = await running();
    if (!active()) return interrupted(turn, {});
    if (gone) return refuse("That window is no longer open, or belongs to another app. Observe the screen again.");
    if (multiple) {
      return refuse(`Several windows may match${knownHandles(current, matches)}. Use open_app with window set to the handle of the one to bring forward.`);
    }
    if (!target && !entries.length) return refuse("No matching window or installed app. Check spelling with findApp.");
    const targetKind = deniedKind(target);
    if (targetKind) return refuse(refusedApp(targetKind));
    if (native && target && !target.programs.length) return refuse("KDE could not verify the app.");
    const warning = !target && warningReason(app.exec);
    if (warning && !await confirmWarning(turn, warning)) return interrupted(turn, {});
    const name = screenText(handle && !action.app ? appLabel(target) : app.name).slice(0, 80);
    if (!current.approvedApps.has(name)) {
      const answer = await ask(turn, "app", target ? `Bring ${name} to the front?` : `Open ${name}?`, { app: name });
      if (!active()) return interrupted(turn, {});
      if (answer !== "allow") return refuse("The user declined this app. Do not repeat the request.");
      current.approvedApps.add(name);
    }
    const latest = await running();
    if (!active() || !checkPointer(turn, await readPointer(turn))) return interrupted(turn, {});
    if (latest.multiple || latest.gone || !sameWindow(latest.target, target) || deniedKind(latest.target)
        || (target && native && !latest.target.programs.length)) return refuse("The app changed before activation. Check the windows again.");
    current.steps++;
    try {
      if (target) {
        if (native) await driver.activateDesktopWindow(target.id, active);
        else if (!latest.target.focused) await driver.requestActivation(target.id, active);
      } else if (!await apps.launch(app, active)) return interrupted(turn, {});
    } catch {
      return refuse("The desktop did not confirm the app request. Check the windows before retrying.");
    }
    if (!active()) return interrupted(turn, {});
    log.write({ event: "action", action: target ? "activate" : "launch", app: name });
    show(target ? "Rem selected the open app." : "Rem requested the installed app.", { turn });
    return { result: { done: 1, appRequest: target ? "activate" : "launch", ...(handle ? { window: handle } : {}),
      message: "Verify the window and focus before continuing. Startup may take a few seconds." } };
  }

  // Move and resize one window, named by its handle from desktopWindows, to a part of
  // its monitor: KDE does the placing, so the window lands exactly on the half asked
  // for. Only a visible window of an app Rem may use, checked again after approval.
  async function placeWindow(turn, action) {
    const { current } = turn;
    const active = () => turn.active() && !current.paused;
    const refuse = stopped => ({ result: { done: 0, stopped }, skipObservation: true });
    if (current.steps >= current.stepLimit) return actionLimitReached(turn);
    const area = Object.hasOwn(PLACES, action.place) ? PLACES[action.place] : null;
    if (!area) return refuse(`Give place as one of ${Object.keys(PLACES).join(", ")}.`);
    if (typeof driver.placeDesktopWindow !== "function") {
      return refuse("Placing windows needs KDE Plasma. Drag the window's title bar or an edge instead.");
    }
    if (handleKind(current, action.window) !== "kde") return refuse("Give window as a handle from desktopWindows.");
    async function find() {
      const list = await readDesktopWindows(turn);
      return list && !list.omitted ? windowByHandle(current, list.windows, action.window) : null;
    }
    const usable = window => window && !window.popup && !window.hidden && window.programs.length && !deniedKind(window);
    const target = await find();
    if (!active()) return interrupted(turn, {});
    if (!target) return refuse("KDE couldn't verify that window. Observe the desktop again.");
    if (deniedKind(target)) return refuse(refusedApp(deniedKind(target)));
    if (!usable(target)) return refuse("Rem can place only a visible, regular app window. Bring a minimized window back with open_app first.");
    const name = screenText(appLabel(target)).slice(0, 80);
    if (!current.approvedApps.has(name)) {
      const answer = await ask(turn, "app", `Let Rem move and resize ${name}?`, { app: name });
      if (!active()) return interrupted(turn, {});
      if (answer !== "allow") return refuse("The user declined this app. Do not repeat the request.");
      current.approvedApps.add(name);
    }
    const latest = await find();
    if (!active() || !checkPointer(turn, await readPointer(turn))) return interrupted(turn, {});
    if (!sameWindow(latest, target) || !usable(latest)) return refuse("The window changed before Rem could place it. Observe the desktop again.");
    current.steps++;
    let placed;
    try {
      placed = await driver.placeDesktopWindow(target.id, area, active);
    } catch {
      return refuse("KDE didn't confirm the move. Observe the desktop before retrying.");
    }
    if (!active()) return interrupted(turn, {});
    log.write({ event: "action", action: "place", app: name });
    // A KDE app view of this window follows it to its new place.
    if (current.native && sameWindow(current.native.target, target)) await current.native.reframe?.().catch(() => null);
    show("Rem placed the window.", { turn });
    return { result: { done: 1, window: action.window, place: action.place,
      ...(placed ? { desktopBounds: placed } : {}),
      message: "Check the window in desktopWindows. A KDE app view of it shows its new size." } };
  }

  // The pixels of rect (native screen pixels) out of a full-screen image, as a new image.
  function cropImage(image, rect) {
    const left = Math.max(0, rect.x);
    const top = Math.max(0, rect.y);
    const width = Math.min(image.width, rect.x + rect.width) - left;
    const height = Math.min(image.height, rect.y + rect.height) - top;
    if (width <= 0 || height <= 0) return null;
    const data = Buffer.alloc(width * height * 4);
    for (let row = 0; row < height; row += 1) {
      const from = ((top + row) * image.width + left) * 4;
      image.data.copy(data, row * width * 4, from, from + width * 4);
    }
    return { width, height, data };
  }

  // What a held_controls reply says when its controls ended, or "" while they run.
  function heldEnding(reason) {
    return {
      lease_ended: "The lease ran out with no update, so Rem let go of everything.",
      released: "Rem let go of everything, as asked.",
      replaced: "Another batch took over, so Rem let go of everything first.",
      stuck: "The view stopped moving while keys were held (stuck), so Rem let go of everything. Look, then back up or turn before going on.",
      changed: "Most of the view changed at once, such as a menu, a cut-scene or something up close, so Rem let go of everything. Look before going on.",
      lost: "The target lock lost its target, so Rem let go of everything. Look and box it again.",
      watch_released: "A watch rule ran and let go of everything, as it said to.",
      no_devices: NO_INPUT_DEVICES,
      action_limit: "The user's action limit was reached, so Rem let go of everything.",
    }[reason] ?? "";
  }

  // held_controls: keys, buttons and a steady mouse movement that keep going between Rem's
  // decisions, under a lease of at most three seconds, with the local reflexes of
  // computer-held.cjs. Every check a key hold or a look has runs before the first key goes
  // down, for everything the controls could press (heldInputs); each update runs them
  // again, and keys that stay wanted stay down. Stop, takeover, a focus change, the user
  // speaking, the end of the turn, any other batch and the lease running out let go of
  // everything. The reply comes after returnAfter seconds, or sooner when something
  // happens, with a filmstrip of small frames from the window.
  async function heldControls(turn, request, raw) {
    const { current, driver } = turn;
    if (typeof driver.moveBy !== "function" || typeof driver.watchInput !== "function" || typeof driver.press !== "function") {
      throw new Error("Held controls work in apps on X11, XWayland and Windows, not in a KDE app view or on macOS.");
    }
    if (raw.release === true) {
      const running = current.held?.runner.running;
      prepareHeld(raw);
      const { runner } = current.held ?? {};
      if (running) await runner.stop("released");
      const summary = runner ? runner.report().summary : { active: false };
      return { result: { done: running ? 1 : 0, held: summary }, skipObservation: request.screenshot === false };
    }
    const screen = await readScreen(turn);
    if (!screen || !turn.active() || current.paused) return interrupted(turn, {});
    if (current.steps >= current.stepLimit) return actionLimitReached(turn, 0);
    const devices = await readForTurn(turn, () => current.watchingDevices ?? null);
    if (!turn.active() || current.paused) return interrupted(turn, {});
    if (!devices || devices.closed) {
      log.write({ event: "refused", action: "held_controls" });
      return { result: { done: 0, stopped: NO_INPUT_DEVICES }, skipObservation: true };
    }
    if (!checkPointer(turn, await readPointer(turn))) return interrupted(turn, {});
    let windows = await readWindows(turn);
    if (!windows || !turn.active() || current.paused) return interrupted(turn, {});
    const focused = keyTarget(windows, current.point, turn.driver?.kind);
    if (turn.pinned && !sameWindow(permittedFocus(windows), turn.pinned)) {
      return { result: { done: 0, stopped: "The selected window doesn't have focus. Bring it forward with open_app and its window handle first." }, skipObservation: true };
    }
    let existing = current.held?.runner.running ? current.held : null;
    if (existing && !sameWindow(focused, existing.target)) {
      await existing.runner.stop("check");
      existing = null;
    }
    // Boxes Rem gives in full-view pixels, in the window's own native pixels.
    const box = (rect, name) => {
      if (!focused) throw new Error("No window has focus to use held controls in.");
      const start = nativePoint(screen, Math.max(0, rect.x), Math.max(0, rect.y));
      const view = screenshotSize(screen);
      const right = Math.min(screen.width, Math.round((rect.x + rect.width) / view.scale));
      const bottom = Math.min(screen.height, Math.round((rect.y + rect.height) / view.scale));
      const x = Math.max(start.x, focused.x);
      const y = Math.max(start.y, focused.y);
      const width = Math.min(right, focused.x + focused.width) - x;
      const height = Math.min(bottom, focused.y + focused.height) - y;
      if (width < 2 || height < 2) throw new Error(`${name[0].toUpperCase()}${name.slice(1)} must be inside the focused window.`);
      return { x: x - focused.x, y: y - focused.y, width, height };
    };
    const update = prepareHeld(raw, { box });
    // Everything these controls could have down at once goes through the gate as one key
    // combination, with mouse input: app approval, refused apps, desktop shortcuts, browser
    // and file dialog keys, and the pointer over the focused window.
    const merged = { ...(existing?.runner.state ?? {}), ...update };
    const { keys } = heldInputs(merged);
    const gated = { type: "key", keys: keys.join("+"), during: [], intent: raw.intent };
    // Each combination on its own is refused before the gate can ask anything about it.
    const switcher = heldRefusal(keys)
      || heldComboRefusal(keys, turn.firefox || keyTarget(windows, current.point, turn.driver?.kind), turn.driver?.target?.dialog);
    const gate = switcher ? { refusal: switcher } : await gateAction(turn, gated, windows);
    if (!turn.active()) return interrupted(turn, {});
    let refusal = gate.refusal;
    if (!refusal) {
      try {
        refusal = await focusRefusal(turn, gate.target);
      } catch (error) {
        return windowScanFailure(turn, 0, "held_controls", error);
      }
    }
    if (!refusal) {
      try {
        windows = await readWindows(turn);
      } catch (error) {
        return windowScanFailure(turn, 0, "held_controls", error);
      }
      if (!windows || !turn.active() || current.paused) return interrupted(turn, {});
      if (!checkPointer(turn, await readPointer(turn))) return interrupted(turn, {});
      refusal = heldPointerRefusal(windows, current.point, gate.target);
    }
    if (!turn.active()) return interrupted(turn, {});
    if (current.paused) return interrupted(turn, {});
    if (refusal) {
      if (existing) await existing.runner.stop("check");
      log.write({ event: "refused", action: "held_controls" });
      return { result: { done: 0, stopped: refusal }, skipObservation: true };
    }
    const target = gate.target;
    let held = existing;
    if (!held) {
      const leaseTurn = trackRequest(current, turn.grant);
      const ownBefore = devices.own;
      let rect = { x: target.x, y: target.y, width: target.width, height: target.height };
      let latest = windows;
      const live = () => leaseTurn.active() && !current.paused && session === current;
      // Mouse input needs the pointer kept over the window: a game holds it there.
      const usesMouse = () => {
        const state = runner.state;
        return Boolean(state.turn.dx || state.turn.dy || state.track || state.buttons.length || state.pulse.some((pulse) => pulse.button)
          || state.watch.some((rule) => rule.steps.some((step) => step.type !== "key")));
      };
      // Right before each key or button goes down, on a fresh window list: the window the
      // gate checked must still have focus, and a button needs the pointer over it. The
      // 150 ms check (check()) alone let a press land in a window that had just taken focus,
      // or a click Rem aimed with a look land on Raticode's own bar. Returns why not, or "".
      const beforeDown = async (mouse) => {
        const list = await readWindows(leaseTurn);
        if (!live()) return "";
        if (!list) return "Rem couldn't read the windows, so it let go of everything. Observe the screen before going on.";
        latest = list;
        const now = keyTarget(list, current.point, turn.driver?.kind);
        if (deniedKind(now) || !sameWindow(now, target)) {
          const kind = deniedKind(now);
          return `Focus moved to ${kind ? KIND_NAMES[kind] : now ? appLabel(now) : "the desktop"}, so Rem let go of everything. Observe the screen before going on.`;
        }
        if (!mouse) return "";
        const point = await readPointer(leaseTurn);
        if (!live()) return "";
        if (point) current.point = point;
        return pointerStillIn(list, point, target, "using held controls");
      };
      const io = {
        live,
        window: { width: rect.width, height: rect.height },
        aim: { x: rect.width / 2, y: rect.height / 2 },
        async press(key, down) {
          if (down) {
            const why = await beforeDown(false);
            if (why) return why;
            if (!live()) return false;
          }
          try {
            return await driver.press(key, down, down ? live : undefined);
          } catch (error) {
            if (!(error instanceof KeyboardRefusal)) unconfirmedKeyboard = driver;
            throw error;
          }
        },
        async button(name, down) {
          const button = HELD_BUTTONS[name];
          if (down) {
            const why = await beforeDown(true);
            if (why) return why;
            if (!live()) return false;
          }
          try {
            return await driver.button(button, down, down ? live : undefined);
          } catch (error) {
            if (!down) unconfirmedRelease = button;
            throw error;
          }
        },
        moveBy: (dx, dy) => driver.moveBy(dx, dy, live),
        async confirmOwn() {
          if (devicesWatched(leaseTurn)) return true;
          return seenOwn(devices, ownBefore);
        },
        async capture() {
          const area = {
            x: Math.max(0, rect.x), y: Math.max(0, rect.y),
            width: Math.min(screen.width, rect.x + rect.width) - Math.max(0, rect.x),
            height: Math.min(screen.height, rect.y + rect.height) - Math.max(0, rect.y),
          };
          if (area.width < 8 || area.height < 8 || !live()) return null;
          let image;
          try {
            image = await readForTurn(leaseTurn, () => driver.capture(area));
          } catch (error) {
            if (error?.code !== 8 || typeof driver.captureWindow !== "function") throw error;
            image = await readForTurn(leaseTurn, () => driver.captureWindow(target, area, () => !live(), { redirect: false }));
          }
          if (!image || !live()) return null;
          // A restricted window can open between the last check and the capture: mask what
          // either list shows, read again after the capture.
          const after = await readWindows(leaseTurn);
          if (!after || !live()) return null;
          const restricted = [...latest, ...after].filter((window) => deniedKind(window));
          latest = after;
          if (restricted.length && !await blackOut(image, restricted, area, () => !live())) return null;
          return image;
        },
        async check() {
          const list = await readWindows(leaseTurn);
          if (!list || !live()) return "";
          latest = list;
          const now = keyTarget(list, current.point, turn.driver?.kind);
          if (deniedKind(now) || !sameWindow(now, target)) {
            const kind = deniedKind(now);
            return `Focus moved to ${kind ? KIND_NAMES[kind] : now ? appLabel(now) : "the desktop"}, so Rem let go of everything. Observe the screen before going on.`;
          }
          rect = { x: now.x, y: now.y, width: now.width, height: now.height };
          if (!usesMouse()) return "";
          const point = await readPointer(leaseTurn);
          if (!live()) return "";
          if (point) current.point = point;
          return pointerStillIn(list, point, target, "using held controls");
        },
        step() {
          if (session !== current) return false;
          if (current.steps >= current.stepLimit) {
            setImmediate(() => { if (session === current) stop("steps"); });
            return false;
          }
          current.steps += 1;
          return true;
        },
        reference() {
          const frame = current.lastFrame;
          if (!frame || frame.screen !== current.screen) return null;
          return cropImage(frame.image, rect);
        },
      };
      const runner = createHeldRunner({
        io,
        onEnd: ({ reason, error }) => {
          current.requests.delete(leaseTurn);
          if (current.held?.runner === runner) current.holding = false;
          log.write({ event: "held-ended", reason, ...(error ? { error: screenText(error.message) } : {}) });
        },
      });
      held = { runner, target, startedAt: now() };
      current.held = held;
      current.holding = true;
    }
    turn.actionStatus = raw.intent ? `Rem: ${screenText(raw.intent).slice(0, 120)}` : "Rem is using held controls.";
    show(turn.actionStatus, { turn });
    const started = performance.now();
    held.runner.update(update, { first: !existing });
    current.steps += 1;
    log.write({ event: "action", action: "held_controls", app: appLabel(target) });
    const lease = update.seconds ?? LEASE_SECONDS;
    const returnAfter = Math.min(update.returnAfter ?? Math.min(RETURN_SECONDS, lease), lease + 0.25);
    const { promise: cancelled, resolve: cancel } = Promise.withResolvers();
    turn.waits.add(cancel);
    try {
      await held.runner.waitFor(returnAfter * 1000, cancelled);
    } finally {
      turn.waits.delete(cancel);
    }
    // A short settle so a reason the runner is still releasing for is in the report.
    if (!held.runner.running) await held.runner.ended;
    const since = Math.min(started, performance.now() - 1000);
    const report = held.runner.report({ since });
    const frames = [];
    for (const frame of report.frames) {
      const encoded = await encode(frame.image, { width: frame.image.width, height: frame.image.height }, () => false, { quality: 60 });
      if (encoded?.data) frames.push({ ...encoded, secondsAgo: frame.secondsAgo });
    }
    const summary = { ...report.summary, ...(frames.length ? { frames: frames.map((frame) => frame.secondsAgo) } : {}) };
    const reason = held.runner.running ? "" : held.runner.reason;
    const filmstrip = frames.map(({ data, mimeType }) => ({ data, mimeType }));
    const extra = filmstrip.length ? { frames: filmstrip } : {};
    if (!held.runner.running && held.runner.error && !(held.runner.error instanceof KeyboardRefusal)) {
      const failure = failedAction(turn, 1, "held_controls", null, "Rem let go of everything after an input error.",
        { driverError: screenText(held.runner.error.message) });
      return { ...failure, result: { ...failure.result, held: summary }, ...extra };
    }
    if (["takeover", "interrupted", "stopped", "voice"].includes(reason) || !turn.active() || current.paused) {
      const { result } = interrupted(turn, { done: 1, stopped: "Rem let go of everything." });
      return { result: { ...result, held: summary }, skipObservation: true, ...extra };
    }
    const ending = heldEnding(reason) || (reason === "check" ? held.runner.message : "");
    return { result: { done: 1, held: summary, ...(ending ? { stopped: ending } : {}) }, ...extra };
  }

  // A key action's keyboard watch starts before its last focus check. Make sure no
  // early exit from the batch leaves it running.
  async function act(turn, request) {
    try {
      return await actBatch(turn, request);
    } finally {
      turn.keyGuard?.stop();
      turn.keyGuard = null;
    }
  }

  async function actBatch(turn, request) {
    const { driver } = turn;
    const { current } = turn;
    const actions = Array.isArray(request.actions) ? request.actions : [];
    if (!actions.length || actions.length > MAX_BATCH) throw new Error(`Send between 1 and ${MAX_BATCH} actions.`);
    // Waiting for a slow app is a batch of its own: no input goes out while it lasts.
    if (actions.some(item => item?.type === "wait" && item.until === "app_ready")) {
      if (actions.length !== 1 || request.browser !== undefined) throw new Error('Use a wait with until="app_ready" by itself, then check the screen.');
      return waitForAppAction(turn, actions[0]);
    }

    if (request.browser !== undefined && (request.browser !== "firefox"
      || actions.some(action => !ACTIONS.has(action?.type)))) {
      throw new Error('Use browser="firefox" with ordinary input or wait actions.');
    }
    // handle() waits for the user to give control back first; this is a takeover since.
    if (current.paused) return { result: { done: 0, paused: true, message: PAUSED_MESSAGE } };
    const heldAlone = actions.length === 1 && actions[0]?.type === "held_controls";
    if (!heldAlone && actions.some(item => item?.type === "held_controls")) {
      throw new Error("Use held_controls by itself in a batch.");
    }
    // Any other batch lets go of the held controls first: one thing drives the keys at a time.
    let heldReleased = false;
    if (!heldAlone && current.held?.runner.running) {
      await current.held.runner.stop("replaced");
      heldReleased = true;
      if (!turn.active()) return interrupted(turn, {});
    }
    // Input changes the screen, so drawings of the old screen go first. Waiting alone keeps them.
    if (actions.some(item => item?.type !== "wait")) await clearDrawings();
    if (actions.some(item => item?.type === "open_app")) {
      if (actions.length !== 1 || request.browser || request.window !== undefined) throw new Error("Use open_app by itself, then check the window.");
      return openApp(turn, actions[0]);
    }
    if (actions.some(item => item?.type === "place_window")) {
      if (actions.length !== 1 || request.browser || request.window !== undefined) throw new Error("Use place_window by itself, then check the window.");
      return placeWindow(turn, actions[0]);
    }
    // An X11 window handle pins the batch to that window: keys and typing need it to
    // have focus, and clicks and drags must land in it.
    if (request.window !== undefined && driver.kind !== "wayland") {
      if (handleKind(current, request.window) !== "x11") throw new Error("KDE app views are unavailable on this display. Use a window from windows.");
      const windows = await readWindows(turn);
      if (!windows || !turn.active() || current.paused) return interrupted(turn, {});
      const chosen = windowByHandle(current, windows, request.window);
      if (!chosen) return { result: { done: 0, stopped: "That window is no longer open. Observe the screen again." }, skipObservation: true };
      const kind = deniedKind(chosen);
      if (kind) return { result: { done: 0, stopped: refusedApp(kind) }, skipObservation: true };
      if (request.browser === "firefox") {
        if (!isFirefoxWindow(chosen)) throw new Error('browser="firefox" needs the handle of a Firefox window.');
        turn.firefox = chosen;
        turn.firefoxPinned = true;
      } else turn.pinned = chosen;
    }
    if (unconfirmedKeyboard) {
      // A different display cannot confirm the original driver's releases.
      const up = await readForTurn(turn, () => unconfirmedKeyboard.allKeysUp(), WATCH_MS).catch(() => false);
      if (!turn.active() || current.paused) return interrupted(turn, {});
      if (up !== true) {
        const stopped = "Rem can't confirm all keys are up. No input was sent.";
        return { result: { done: 0, stopped }, skipObservation: true };
      }
      unconfirmedKeyboard = null;
    }
    if (heldAlone) {
      if (request.browser !== undefined || request.region !== undefined || request.regionRef !== undefined) {
        throw new Error("Use held_controls without browser or region.");
      }
      return heldControls(turn, request, { ...actions[0] });
    }
    if (request.regionRef !== undefined) throw new Error("Put regionRef on the click, drag, move or scroll action.");
    if (request.sameWindow !== undefined && typeof request.sameWindow !== "boolean") throw new Error("Use true or false for sameWindow.");
    const screen = await readScreen(turn);
    if (!screen) return interrupted(turn, {});
    // Reject invalid regions before input. Observe maps the region again in case the screen changed.
    if (request.region !== undefined) nativeRegion(screen, screenshotSize(screen), request);
    let done = 0;
    let stopped = "";
    let beforeInput;
    let focusChanged;
    let checkBeforeInput = true;
    // A wait-only batch can settle from the start. Each new input restarts the interval.
    let idleSince = now();
    for (const raw of actions) {
      if (!turn.active()) return interrupted(turn, { done });
      const action = { ...raw };
      // Each look, click or scroll a hold runs counts as an action of its own.
      const nestedSteps = Array.isArray(action.during) ? action.during.length : 0;
      if (current.steps + nestedSteps >= current.stepLimit) return actionLimitReached(turn, done);
      try {
        prepareAction(turn, screen, action);
      } catch (error) {
        stopped = rejectedAction(done, action.type, error);
        break;
      }
      // Telling the user's hands from Rem's needs the session's device watch, which starts
      // with the session. Without one nothing is sent.
      if (action.type === "look" || action.during) {
        const devices = await readForTurn(turn, () => current.watchingDevices ?? null);
        if (!turn.active() || current.paused) return interrupted(turn, { done });
        if (!devices || devices.closed) {
          stopped = NO_INPUT_DEVICES;
          log.write({ event: "refused", action: action.type });
          break;
        }
      }
      // Continue and Resume clear the old position. Read it before choosing the
      // keyboard target and check again after a delay, outside the wait timer.
      if (checkBeforeInput || !current.point) {
        if (!checkPointer(turn, await readPointer(turn))) return interrupted(turn, { done });
        // A lost acknowledgement doesn't tell us whether the button is up.
        // X11's pointer query reports the first five buttons only. macOS's, Windows' and
        // KDE's pointer reads report none, so the release goes out again, which their
        // drivers confirm or refuse; releasing a button that is already up changes nothing.
        if (unconfirmedRelease && current.point.buttons === undefined) {
          const released = await readForTurn(turn, async () => (await driver.button(unconfirmedRelease, false)) !== false, WATCH_MS)
            .catch(() => false);
          if (!turn.active() || current.paused) return interrupted(turn, { done });
          if (!released) return { result: { done, stopped: "Rem can't confirm the mouse button is up. No input was sent." }, skipObservation: true };
          unconfirmedRelease = 0;
        }
        if (unconfirmedRelease) {
          if (unconfirmedRelease > 5 || current.point.buttons !== 0) {
            const stopped = unconfirmedRelease > 5
              ? "X11 can't confirm the horizontal scroll button is up. Check the mouse and restart Raticode before using Computer again."
              : "Rem can't confirm the mouse button is up. No input was sent.";
            return { result: { done, stopped }, skipObservation: true };
          }
          unconfirmedRelease = 0;
        }
        checkBeforeInput = false;
      }
      // The first title scan and all later polls share one deadline. A stalled
      // first scan leaves no verified window to observe or to poll again.
      const waitMs = action.type === "wait"
        ? Math.min(Math.max(Number(action.seconds) || 1, 0), MAX_WAIT_SECONDS) * 1000 : 0;
      const titleWait = action.until === "title_contains";
      const titleDeadline = titleWait ? now() + waitMs : undefined;
      let windows;
      try {
        windows = await readWindows(turn, titleWait ? waitMs : undefined, navigatesCloseUp(action) ? WITH_POPUPS : undefined);
      } catch (error) {
        // An unreadable initial window list still rejects the request before input.
        if (!done) throw error;
        return windowScanFailure(turn, done, action.type, error);
      }
      if (!turn.active() || current.paused) return interrupted(turn, { done });
      if (titleWait && (!windows || now() > titleDeadline)) {
        current.steps += 1;
        log.write({ event: "action", action: action.type });
        const observationError = "The first window scan didn't finish before the title wait ended.";
        return { result: { done: done + 1, titleMatched: false, observationError }, skipObservation: true };
      }
      if (!windows) return interrupted(turn, { done });
      if (request.browser === "firefox") {
        turn.firefox ??= firefoxWindow(windows);
        if (!turn.firefox) {
          if (!done && driver.desktopWindows && !windows.some(isFirefoxWindow)) return openDesktopTab(turn, screen, actions);
          stopped = "No unique Firefox window. If several are open, pass window with the handle of the one to use. Check installedApps and the open windows. Use open_app if Firefox is closed.";
          break;
        }
        if (!firefoxFocused(windows, turn.firefox)
          && (done || !["key", "type"].includes(action.type) || !driver.requestActivation)) {
          stopped = "The selected Firefox window is no longer focused. Check the open windows before continuing.";
          break;
        }
      }
      if (turn.firefox && POINTER_ACTIONS.has(action.type)
        && pointerTargets(action, windows).some(w => !sameWindow(w, turn.firefox))) {
        stopped = "The pointer target is outside the selected Firefox window.";
        break;
      }
      if (turn.pinned) {
        const pointer = POINTER_ACTIONS.has(action.type);
        if (!windows.some(w => sameWindow(w, turn.pinned))) {
          stopped = "The selected window closed. Observe the screen again.";
          break;
        }
        if (pointer && pointerTargets(action, windows).some(w => !sameWindow(w, turn.pinned))) {
          stopped = "The pointer target is outside the selected window.";
          break;
        }
        if (["key", "type"].includes(action.type) && !sameWindow(permittedFocus(windows), turn.pinned)) {
          stopped = "The selected window doesn't have focus. Bring it forward with open_app and its window handle first.";
          break;
        }
      }
      // A dialog can open between the last poll and the next input.
      if (focusChanged?.(windows)) return { result: { done, focusChanged: true } };
      focusChanged = null;
      if (request.sameWindow && !done) turn.batchWindow = permittedFocus(windows);
      const targetError = targetRefusal(turn, windows, action);
      if (targetError) {
        log.write({ event: "refused", action: action.type });
        return { result: { done, stopped: targetError, targetChanged: true } };
      }
      const gate = await gateAction(turn, action, windows);
      if (!turn.active()) return interrupted(turn, { done });
      if (gate.recheckTargets) {
        try {
          windows = await readWindows(turn);
        } catch (error) {
          return windowScanFailure(turn, done, action.type, error);
        }
        if (!windows || !turn.active() || current.paused) return interrupted(turn, { done });
        const reason = targetRefusal(turn, windows, action) || pointerRefusal(action, gate.touched, windows, { afterApproval: true });
        if (reason) {
          if (!pending.size) show(`Target changed. Rem skipped the ${pointerName(action.type)}.`);
          log.write({ event: "refused", action: action.type });
          return { result: { done, stopped: reason, targetChanged: true } };
        }
      }
      // Typing checks the focus before each of its pieces instead.
      let refusal = gate.refusal;
      // Rem's ctrl+c or ctrl+x replaces what it remembered. The clipboard's owner is read
      // before the focus check, so nothing new comes between that check and the keys.
      let copy = null;
      if (!refusal && copiesToClipboard(policyAction(action, turn.driver?.kind))) {
        copy = { previous: current.copiedOwner };
        current.copiedOwner = null;
        copy.before = await readClipboardOwner(turn);
        if (!turn.active()) return interrupted(turn, { done });
      }
      if (!refusal && (action.type === "key" || action.type === "look" || (turn.firefox && action.type === "type"))) {
        try {
          if (turn.firefox && !turn.firefox.focused && !done) {
            refusal = await activateFirefox(turn);
            if (!turn.active() || current.paused) return interrupted(turn, { done });
          }
          if (!refusal) {
            if (action.type === "key") turn.keyGuard = watchKeyboard(turn);
            refusal = await focusRefusal(turn, gate.target);
            if (!refusal && turn.keyGuard?.changed()) refusal = BATCH_TARGET_CHANGED;
          }
        } catch (error) {
          return windowScanFailure(turn, done, action.type, error);
        }
      }
      // The last checks before a look or a hold with mouse input: a fresh window list and
      // pointer, after any OK the gate waited for, with the pointer over the focused window.
      if (!refusal && (action.type === "look" || action.during)) {
        try {
          windows = await readWindows(turn);
        } catch (error) {
          return windowScanFailure(turn, done, action.type, error);
        }
        if (!windows || !turn.active() || current.paused) return interrupted(turn, { done });
        if (!checkPointer(turn, await readPointer(turn))) return interrupted(turn, { done });
        refusal = heldPointerRefusal(windows, current.point, gate.target);
      }
      if (!turn.active()) return interrupted(turn, { done });
      if (refusal) {
        log.write({ event: "refused", action: action.type });
        if (turn.batchWindow && !gate.refusal) return { result: { done, stopped: refusal, targetChanged: true } };
        stopped = refusal;
        break;
      }
      if (current.paused) { stopped = "The user paused Rem before this action."; break; }
      turn.actionStatus = action.intent ? `Rem: ${screenText(action.intent).slice(0, 120)}` : "Rem is using your computer.";
      show(turn.actionStatus, { turn });
      let waitResult;
      let titleMatched = false;
      if (action.type === "wait") {
        let focusId;
        let titleWindow;
        let lostTitleTarget = false;
        let checkWindows;
        if (action.until === "focus_changed") {
          // A click can open its dialog before the wait even starts.
          const focused = windows.find((window) => window.focused);
          const original = beforeInput ? beforeInput.find((window) => window.focused) : focused;
          if (focused?.focusedByManager && focused.id === original?.id && !deniedKind(focused)) {
            focusId = focused.id;
          }
          focusChanged = (list) => list.some((window) => window.focused && window.id !== original?.id && !deniedKind(window));
          checkWindows = (list) => focusChanged(list) && "focus_changed";
        } else if (titleWait) {
          // Don't follow a replacement opened by the previous action. Even a
          // stable active window ID requires a fresh title and permission check.
          const original = permittedFocus(beforeInput ?? windows);
          titleWindow = permittedFocus(windows);
          checkWindows = (list, complete = true) => {
            const at = now();
            if (at > titleDeadline) return "timeout";
            if (complete) turn.titleScan = { windows: list, at };
            const focused = permittedFocus(list);
            // A replacement seen in a focused read still ends the batch if
            // the original window comes back during the full scan.
            lostTitleTarget ||= !original || !focused || !sameWindow(focused, original);
            if (lostTitleTarget) return "target_changed";
            // A focused read updates its row without renewing the age of
            // the other windows. Only the full scan can refresh the list.
            if (!complete) turn.titleScan.focused = focused;
            titleMatched ||= String(focused.title ?? "").includes(action.title);
            return titleMatched && "title_matched";
          };
        }
        const last = titleWait || done + 1 === actions.length;
        waitResult = checkWindows?.(windows);
        if (!waitResult) {
          const remaining = titleWait ? titleDeadline - now() : waitMs;
          try {
            waitResult = titleWait && remaining <= 0 ? "timeout"
              : await waitFor(turn, remaining, { checkWindows, focusId, titleWindow, last });
          } catch (error) {
            return windowScanFailure(turn, done, action.type, error);
          }
        }
        if (waitResult === "interrupted") return interrupted(turn, { done });
        if (lostTitleTarget) {
          const stopped = "The window lost focus or Rem can no longer verify access. Rem skipped the rest of the batch.";
          log.write({ event: "refused", action: action.type });
          return { result: { done, stopped, targetChanged: true } };
        }
        checkBeforeInput = true;
      } else if (action.type === "type") {
        const typed = await typeChecked(turn, String(action.text), gate.target, done);
        if (typed.failure) return typed.failure;
        idleSince = typed.lastTypedAt ?? idleSince;
        if (typed.stopped) {
          if (session === current) {
            if (typed.sent) current.steps += 1;
            log.write({ event: typed.completed ? "action" : "refused", action: action.type });
          }
          stopped = typed.stopped;
          if (typed.paused) return { result: { done, stopped, paused: true } };
          if (typed.targetChanged) return { result: { done: typed.completed ? done + 1 : done, stopped, targetChanged: true } };
          break;
        }
      } else if (action.type === "key") {
        const keys = String(action.keys || "");
        const times = action.repeat ?? 1;
        // A hold ends early on Stop, takeover, a focus change or a failure of its during
        // list. The driver releases the keys whichever way it ends, after any button the
        // during list pressed.
        let held;
        let holdError;
        let nested = null;
        const hold = action.holdSeconds === undefined ? undefined : async () => {
          // Keep the takeover watcher running while the keys are down.
          current.acting = false;
          try {
            // Rem's key presses must have shown up as Rem's before the mouse joins in.
            if (action.during && current.devices && !current.devices.closed) await seenOwn(current.devices, 0);
            if (action.during && !devicesWatched(turn)) {
              nested = { stopped: NO_INPUT_DEVICES, done: 0, started: 0 };
              return;
            }
            const work = action.during && ((open) => runDuring(turn, action.during, gate.target, windows, open));
            const watched = await whileWatched(turn, action.holdSeconds * 1000, gate.target, work);
            if (watched.ended?.error) holdError = watched.ended.error;
            else held = watched.ended;
            nested = watched.outcome;
          } finally {
            current.acting = true;
          }
        };
        // A sameWindow batch watches the window through each press.
        const guard = turn.keyGuard ?? watchKeyboard(turn);
        turn.keyGuard = guard;
        // Set once the presses end, however they end.
        let keyTargetChanged;
        // The Esc shortcut would swallow Rem's own Esc, so it steps aside for it.
        const press = () => driver.keys(keys, guard.active, hold, guard.confirmFocus);
        const pauseEscape = shortcuts && /(^|\+)\s*esc(ape)?\s*$/i.test(keys);
        let pressed = 0;
        let repeatRefusal = "";
        try {
          while (pressed < times) {
            if (pressed) {
              // Every repeat checks the keyboard target again. The takeover
              // watcher runs between presses.
              if (bareFunctionKey(keys) && await waitFor(turn, FUNCTION_KEY_SETTLE_MS) === "interrupted") break;
              try {
                repeatRefusal = await focusRefusal(turn, gate.target);
              } catch (error) {
                if (session === current) current.steps += 1;
                return windowScanFailure(turn, done, action.type, error);
              }
              if (repeatRefusal || !turn.active() || current.paused || guard.changed()) break;
            }
            current.acting = true;
            let sent;
            try {
              sent = await sendKeyboardInput(driver, pauseEscape ? () => shortcuts.pauseEscape(press) : press);
            } finally {
              current.acting = false;
            }
            if (sent === false) break;
            pressed += 1;
          }
        } catch (error) {
          if (pressed && session === current) current.steps += 1;
          if (!(error instanceof KeyboardRefusal)) return keyboardFailure(turn, done, error);
          stopped = rejectedAction(done, action.type, error);
          log.write({ event: "refused", action: action.type });
          break;
        } finally {
          keyTargetChanged = guard.changed();
          guard.stop();
          turn.keyGuard = null;
        }
        if (keyTargetChanged && turn.active() && !current.paused) {
          const complete = pressed === times;
          if (pressed && session === current) current.steps += 1;
          log.write({ event: complete ? "action" : "refused", action: action.type });
          const progress = pressed && !complete ? `Rem pressed ${screenText(keys)} ${pressed} of ${times} times. ` : "";
          return { result: { done: complete ? done + 1 : done, stopped: `${progress}${BATCH_TARGET_CHANGED}`, targetChanged: true } };
        }
        if (copy && pressed) await rememberCopy(turn, copy.before, copy.previous);
        if (pressed) idleSince = now();
        if (pressed < times) {
          const progress = pressed ? `Rem pressed ${screenText(keys)} ${pressed} of ${times} times.` : undefined;
          if (pressed && session === current) current.steps += 1;
          if (!turn.active() || current.paused || !repeatRefusal) return interrupted(turn, { done, stopped: progress });
          stopped = `${progress} ${repeatRefusal} Rem skipped the rest of the batch.`;
          log.write({ event: "refused", action: action.type });
          break;
        }
        // The looks, clicks and scrolls the hold ran count as actions too.
        if (nested?.started && session === current) current.steps += nested.started;
        const during = action.during
          ? ` Rem finished ${nested?.done ?? 0} of ${action.during.length} mouse ${action.during.length === 1 ? "action" : "actions"} during the hold.` : "";
        if (nested?.failed || nested?.hung) {
          const reason = nested.hung
            ? "A mouse action during the hold didn't finish in time, so Rem released the keys."
            : `The mouse action during the hold failed, so Rem released the keys.${during}`;
          if (session === current) current.steps += 1;
          return failedAction(turn, done, action.type, null, reason, nested.error ? { driverError: screenText(nested.error.message) } : {});
        }
        if (holdError) {
          if (session === current) current.steps += 1;
          return windowScanFailure(turn, done, action.type, holdError);
        }
        if (held === "interrupted") {
          if (session === current) current.steps += 1;
          return interrupted(turn, { done, stopped: `Rem released ${screenText(keys)} before the hold ended.${during}` });
        }
        if (held === "focus_changed") {
          if (session === current) current.steps += 1;
          stopped = `Focus moved while Rem held ${screenText(keys)}, so Rem released it early and skipped the rest of the batch.${during} Observe the screen before going on.`;
          log.write({ event: "refused", action: action.type });
          break;
        }
        if (nested?.stopped) {
          if (session === current) current.steps += 1;
          stopped = `${nested.stopped} Rem released ${screenText(keys)} and skipped the rest of the batch.${during}`;
          log.write({ event: "refused", action: action.type });
          break;
        }
      } else if (action.type === "look") {
        // The watch gives the steps' own time and the pointer reads between them some room.
        const watched = await whileWatched(turn, action.seconds * 1000 + 500, gate.target,
          (open) => lookChecked(turn, action, gate.target, windows, () => open() && turn.active() && !current.paused),
          { endWithWork: true });
        const outcome = watched.outcome;
        const complete = outcome?.complete && ["done", "timeout"].includes(watched.ended);
        // A look that stopped part way still counts once its first step went out.
        if (!complete && outcome?.sent && session === current) current.steps += 1;
        if (outcome?.failed || outcome?.hung) {
          const reason = outcome.hung ? "The look didn't finish in time." : "The driver couldn't confirm the mouse move.";
          return failedAction(turn, done, action.type, null, reason, outcome.error ? { driverError: screenText(outcome.error.message) } : {});
        }
        if (watched.ended?.error) return windowScanFailure(turn, done, action.type, watched.ended.error);
        if (watched.ended === "interrupted") return interrupted(turn, { done, stopped: "Rem stopped looking around part way." });
        if (!complete) {
          stopped = watched.ended === "focus_changed"
            ? "Focus moved while Rem looked around, so it stopped part way and skipped the rest of the batch. Observe the screen before going on."
            : `${outcome?.stopped || "The look stopped part way."} Rem skipped the rest of the batch.`;
          log.write({ event: "refused", action: action.type });
          break;
        }
        idleSince = now();
      } else {
        const partial = await mouseChecked(turn, action, gate.touched);
        if (partial) {
          if (session === current) {
            if (partial.moved) current.steps += 1;
            log.write({ event: "refused", action: action.type });
          }
          const result = { done, stopped: partial.stopped };
          if (partial.targetChanged && !partial.interrupted) return { result: { ...result, targetChanged: true } };
          return partial.interrupted ? interrupted(turn, result) : { result, skipObservation: true };
        }
        idleSince = now();
        if (request.screenshot !== false) overlay?.settlePointer?.(SCREENSHOT_SETTLE_MS);
      }
      current.steps += 1;
      done += 1;
      log.write({ event: "action", action: action.type, app: appLabel(gate.target || windows.find((window) => window.focused)) });
      if (waitResult === "focus_changed") return { result: { done, focusChanged: true } };
      // A timed-out focus check may still be waiting on X11. Don't start
      // another scan past its deadline unless the caller asked for a view.
      if (action.until === "focus_changed" && waitResult === "timeout" && done === actions.length
          && request.screenshot === false && request.windowDetails !== true) {
        return { result: { done }, skipObservation: true };
      }
      if (titleWait) return { result: { done, titleMatched } };
      beforeInput = action.type === "wait" ? undefined : windows;
      if (action.type === "key" && bareFunctionKey(action.keys)) {
        const result = await waitFor(turn, FUNCTION_KEY_SETTLE_MS);
        if (result === "interrupted") return interrupted(turn, { done });
        checkBeforeInput = true;
      }
    }
    const result = { done, ...(stopped ? { stopped } : {}), ...(heldReleased ? { heldReleased: true } : {}) };
    if (request.screenshot !== false && turn.active()) {
      const remaining = SCREENSHOT_SETTLE_MS - Math.max(0, now() - idleSince);
      if (remaining > 0 && await waitFor(turn, remaining) === "interrupted") return interrupted(turn, result);
    }
    return { result };
  }

  // Waits while live voice input is held. False when the turn ended meanwhile. [softOk]: the
  // call may go on during a soft hold (it sends no new input of its own).
  async function heldInput(turn, softOk = false) {
    while (voice?.holding && !(softOk && voice.holdSoft) && turn.live()) {
      const { promise, resolve } = Promise.withResolvers();
      voice.waiters.add(resolve);
      turn.waits.add(resolve);
      try { await promise; } finally {
        voice?.waiters.delete(resolve);
        turn.waits.delete(resolve);
      }
    }
    // Input stopped before the hold ended stays stopped; this call starts fresh.
    turn.epoch = voice?.steerEpoch ?? 0;
    return turn.live();
  }

  // A permission warning for an instruction as Rem starts on it, including one
  // the user reworded while it ran. Splitting "read the password" and "send
  // it" into two instructions must not hide a warning.
  async function reviewInstruction(turn, item) {
    if (item.reviewed) return true;
    const combined = [voice.previousRequest, item.text].filter(Boolean).join(" ");
    const reason = warningReason(item.text) || warningReason(item.review) || warningReason(combined);
    voice.previousRequest = reason ? "" : combined.slice(-2048);
    if (reason && !await confirmWarning(turn, reason)) return false;
    item.reviewed = true;
    return true;
  }

  // Whether Rem's last batch for the running instruction in live voice failed or was
  // refused (an error or a stop reason), cleared once a batch goes through. Stop, a
  // takeover, a pause and the end of the turn are the user's, not a setback.
  function noteSetback(turn, owner, result, error = null) {
    // needsView: the user spoke or took over, which stopped the batch.
    if (voice?.owner !== owner || voice.needsView || !turn.active() || turn.current.paused || result?.paused) return;
    const item = voice.queue.running();
    if (item) item.setback = Boolean(error || (typeof result?.stopped === "string" && result.stopped));
  }

  // What a soft hold lets through: looking (no input), reading the queue, and held controls
  // already moving, which may go on or let go (they can't type, press Enter or click a point).
  function softHoldAllows(turn, action, request) {
    if (action === "observe" || action === "queue") return true;
    if (action !== "act" || !Array.isArray(request.actions) || request.actions.length !== 1) return false;
    const [only] = request.actions;
    return only?.type === "held_controls" && (only.release === true || Boolean(turn.current.held?.runner.running));
  }

  // The next waiting instruction, taken once it may start: no hold, no question waiting on
  // the user and no unfinished speech that could change it. Null when [ms] pass, the user
  // pauses, or the turn ends (Stop, a takeover: cancelWaits wakes it).
  async function nextInstruction(turn, ms) {
    const deadline = now() + ms;
    while (voice && turn.live() && !(session || voice).paused) {
      if (!voice.holding && !pending.size && voice.ready) {
        const next = voice.queue.take();
        if (next) {
          show();
          return next;
        }
      }
      const left = deadline - now();
      if (left <= 0) return null;
      const waiting = voice;
      await new Promise(resolve => {
        const timer = setTimeout(done, left);
        function done() {
          clearTimeout(timer);
          waiting.nextWaiters.delete(done);
          turn.waits.delete(done);
          resolve();
        }
        waiting.nextWaiters.add(done);
        turn.waits.add(done);
      });
    }
    return null;
  }

  // The screen's structure for computer_act's ifState: the display layout's version, the
  // focused window, the set of windows and live voice's steering. Titles and pixels
  // aren't in it, so a clock in a title or a game's frames don't refuse input.
  function stateKey(turn, windows) {
    const focused = permittedFocus(windows);
    const steering = voice?.owner === turn.current.owner ? voice.steerEpoch : 0;
    const parts = [turn.driver.screenVersion ?? 0, focused?.id ?? "", windows.map(window => String(window.id)).sort(), steering];
    return crypto.createHash("sha256").update(JSON.stringify(parts)).digest("hex").slice(0, 16);
  }

  // What changed since this turn's last look: windows opened, closed, retitled or focused,
  // and the instruction queue. Titles are the screen's words, shown as screen content.
  function changesSince(turn, shown, listed) {
    const { current } = turn;
    const look = { windows: new Map(), focused: "", queue: voice?.owner === current.owner ? voice.queue.view().touchedAt ?? 0 : 0 };
    shown.forEach((window, index) => {
      const entry = listed[index];
      look.windows.set(String(window.id), { window: entry.window, title: entry.title });
      if (window.focused) look.focused = String(window.id);
    });
    current.looks ||= new WeakMap();
    const before = current.looks.get(turn.imageKey);
    current.looks.set(turn.imageKey, look);
    if (!before) return null;
    const changes = [];
    for (const [id, entry] of look.windows) {
      const was = before.windows.get(id);
      if (!was) changes.push({ change: "opened", ...entry });
      else if (was.title !== entry.title) changes.push({ change: "retitled", ...entry });
    }
    for (const [id, entry] of before.windows) if (!look.windows.has(id)) changes.push({ change: "closed", ...entry });
    if (look.focused && look.focused !== before.focused) changes.push({ change: "focused", ...look.windows.get(look.focused) });
    if (look.queue !== before.queue) changes.push({ change: "queue" });
    return changes.slice(0, MAX_CHANGES);
  }

  // Live voice's queue tools, and steering before any other Computer call.
  // Returns a reply, or null to go on with the call.
  async function voiceRequest(turn, action, request) {
    if (!await heldInput(turn, softHoldAllows(turn, action, request)) || !voice) return interrupted(turn, {});
    const { queue } = voice;
    if (action === "queue") {
      queue.takeSteer();
      return { result: { ...queue.view(), running: queue.running()?.id ?? null } };
    }
    if (action === "next") {
      const notes = [];
      const finished = typeof request.finished === "string" ? request.finished : "";
      // Rem's last action on this instruction failed or was refused: the first time Rem
      // calls it finished after that, it gets the instruction back to try another way.
      const working = queue.running();
      if (finished && working?.id === finished && working.setback && !working.retried && working.text === working.takenText) {
        working.retried = true;
        log.write({ event: "retry", reason: "setback" });
        return { observeAfter: true, result: { instruction: { id: working.id, text: working.text }, waiting: queue.waiting, finished: false,
          note: TRY_ANOTHER_WAY } };
      }
      const outcome = finished ? queue.finish(finished) : "";
      if (outcome === "finished" && typeof request.result === "string" && request.result.trim()) showReply(request.result.trim(), false);
      else if (outcome === "changed") notes.push("The user changed that instruction after you took it, so it isn't finished yet.");
      else if (finished && !outcome) notes.push("That instruction isn't in the queue any more, so nothing was marked finished.");
      const steered = queue.takeSteer();
      let next = queue.take();
      show();
      // An open turn: wait here for the next instruction instead of ending the turn, so the
      // worker needn't start again. Not when Rem's goal just left the queue: the turn ends
      // and Rem checks it.
      const wait = Number.isFinite(request.wait) ? Math.min(MAX_NEXT_WAIT_MS, Math.max(0, request.wait * 1000)) : 0;
      const goal = voice.goal;
      const full = (voice.turnCalls ?? 0) >= MAX_OPEN_TURN_CALLS;
      if (!next && wait && full) log.write({ event: "next-wait", ms: 0, outcome: "turn-full" });
      if (!next && wait && !full && !(goal && !queue.view().instructions.some(item => item.text === goal.text))) {
        const since = now();
        next = await nextInstruction(turn, wait);
        if (!turn.live() || !voice) return interrupted(turn, {});
        log.write({ event: "next-wait", ms: Math.round(now() - since), outcome: next ? "instruction" : "empty" });
      }
      if (!next) return { result: { empty: true, note: QUEUE_EMPTY } };
      voice.takenAt = now();
      voice.firstInputLogged = false;
      if (!await reviewInstruction(turn, next.item)) return interrupted(turn, {});
      if (next.again) {
        if (outcome === "changed") notes.push("Do what the new wording adds.");
        else notes.push(steered ? "The user changed this instruction while you worked on it." : "You are still working on this instruction.");
        notes.push("Call computer_next with finished set to its id when it is done.");
      }
      const { id, text } = next.item;
      if (!next.again || steered || outcome === "changed") tell(voice.owner, "instruction", { text });
      const result = { instruction: { id, text }, waiting: queue.waiting, ...(notes.length ? { note: notes.join(" ") } : {}) };
      // The instruction comes with a fresh look at the screen, so Rem's next step can act
      // instead of asking to see it. One Rem already has, unchanged, needs none.
      return { result, observeAfter: !next.again || Boolean(steered) || outcome === "changed" };
    }
    const steered = queue.takeSteer();
    if (steered) {
      voice.needsView = true;
      return { result: { done: 0, stopped: steered } };
    }
    const item = queue.running();
    // Every input belongs to an instruction whose words passed the warning check.
    if (!item && action === "act") return { result: { done: 0, stopped: TAKE_FIRST } };
    if (item && !await reviewInstruction(turn, item)) return interrupted(turn, {});
    return null;
  }

  // [taken], computer_next's reply, with what computer_observe would show now and the
  // installed apps the instruction names. The picture is left out when Rem's last one still
  // shows the screen (imageUnchanged), as right after its own last action. Rem took the
  // instruction either way: a look that fails is reported beside it.
  async function lookFor(turn, taken, onDelivered) {
    const { current } = turn;
    // Stop or the end of the turn ends it all; a correction leaves Rem the instruction.
    const cut = () => ({ result: { ...interrupted(turn, {}).result, ...(turn.live() ? taken : {}) } });
    try {
      // A KDE app view Rem has open stays open, since the next step is often in the same app
      // and opening it again can bring back KDE's sharing prompt.
      const view = current.native && !current.native.closed && current.native.grant === turn.imageKey ? current.native : null;
      if (view) await view.reframe?.().catch(() => null);
      else if (driver.wayland && !current.paused) await selectView(turn, { action: "observe" });
      if (!turn.active()) return cut();
      const reply = await runRequest(turn, { action: "observe", imageOnChange: true }, onDelivered);
      if (!turn.active()) return cut();
      const named = apps.named?.(taken.instruction.text) ?? [];
      const note = [taken.note, reply.result.note].filter(Boolean).join(" ");
      return { ...reply, result: {
        ...reply.result, ...(named.length ? { installedApps: appRows(named) } : {}), ...taken, ...(note ? { note } : {}),
      } };
    } catch (error) {
      if (!turn.active()) return cut();
      return { result: { ...taken, observationError: screenText(error?.message ?? error) || "Could not observe the screen.",
        message: "Call computer_observe to see the screen before acting." } };
    }
  }

  function appRows(found) {
    return found.map(({ id, name }) => ({ id: screenText(id), name: screenText(name) }));
  }

  // One view at a time: chooses the display for an observe or a batch (selectDisplay).
  async function selectView(turn, request) {
    const { current } = turn;
    const switching = current.native || request.waylandApp;
    const anotherRequest = Array.from(current.requests).some(other => other !== turn);
    if (current.selecting || (request.action === "observe" && switching && anotherRequest)) {
      throw new Error("The current Computer request must finish before switching views.");
    }
    current.selecting = true;
    try { await selectDisplay(turn, request); }
    finally { current.selecting = false; }
  }

  // Direct callers receive the reply on return. The loopback service defers
  // the update until the response has finished writing.
  async function handle(request, grant, onDelivered = (commit) => commit(), signal) {
    signal?.throwIfAborted();
    const owner = String(request.agent || "");
    let action = request.action;
    if (!["observe", "act", "point", "ask", "queue", "next"].includes(action)) throw new Error("Unknown computer action.");
    const queued = action === "queue" || action === "next";
    if (queued && voice?.owner !== owner) return { result: { stopped: NO_QUEUE } };
    if (action === "act" && buttonPending) {
      return { result: { done: 0, stopped: "Rem is still releasing a mouse button. No new input was sent." } };
    }
    if (action === "act" && keyboardPending) {
      return { result: { done: 0, stopped: "Rem is still releasing keys. No new input was sent." } };
    }
    // The service looked up the grant before reading the request body.
    if (grant && !grant.isActive()) throw new Error("This turn ended.");
    const current = claim(owner, request.label);
    const turn = trackRequest(current, grant, signal);
    const disconnect = () => cancelRequest(turn);
    signal?.addEventListener("abort", disconnect, { once: true });
    try {
      // No screen read or input until the one-time choice, including when
      // the preview was enabled in a version that predated Auto mode.
      if (!current.permissions.seen) {
        if (current.firstUse) throw new Error("Waiting for the user's RT Computer Use permission choice.");
        current.firstUse = true;
        const choices = ["Use Auto mode", "Use Manual mode"];
        if (!current.permissions.auto) choices.reverse();
        try {
          const choice = await ask(turn, "question",
            "With Computer on, Rem can see your screen, click and type. "
            + "Auto mode lets Rem open apps, paste, send, delete and make purchases. "
            + "Manual mode asks first. Both modes flag suspicious requests for you. "
            + "Say or choose Pause to pause, or choose Stop. Switch modes in Settings › Developer.",
            { choices, firstUse: true });
          if (!turn.active()) return interrupted(turn, {});
          if (!choices.includes(choice)) {
            // Nobody answered: Rem's goal asks again later. Stop: the user's stop.
            stop(choice === null ? "unanswered" : "user-stop");
            return interrupted(turn, {});
          }
          const auto = choice === "Use Auto mode";
          current.permissions.save(auto);
          current.permissions = { auto, seen: true };
        } finally {
          current.firstUse = false;
          if (turn.active()) show();
        }
      }
      // The user has the mouse: input waits for them to give control back instead of Rem
      // asking whether to continue. Then Rem gets a fresh look, never the old plan's input.
      let resumed = false;
      if (action === "act" && current.paused) {
        if (!await waitForResume(turn)) {
          return turn.active() && current.paused
            ? { result: { done: 0, paused: true, stopped: STILL_PAUSED } } : interrupted(turn, {});
        }
        request = { ...request, action: "observe" };
        delete request.actions;
        action = "observe";
        resumed = true;
      }
      if (voice?.owner === owner) {
        voice.turnCalls = (voice.turnCalls ?? 0) + 1;
        const reply = await voiceRequest(turn, action, request);
        if (reply?.observeAfter) return await lookFor(turn, reply.result, onDelivered);
        if (reply) return { result: reply.result };
        if (action === "act" && voice?.needsView) throw new Error("Observe the screen again before acting on the correction.");
      }
      if (action === "act" && request.ifState !== undefined) {
        if (typeof request.ifState !== "string") throw new Error("Give ifState as the state from your last Computer reply.");
        const windows = await readWindows(turn);
        if (!windows || !turn.active()) return interrupted(turn, {});
        if (stateKey(turn, windows) !== request.ifState) {
          log.write({ event: "refused", action: "state-changed" });
          return runRequest(turn, { action: "observe", screenshot: false }, onDelivered)
            .then(reply => ({ ...reply, result: { ...reply.result, done: 0, stateChanged: true, stopped: STATE_CHANGED } }));
        }
      }
      if (action === "act") {
        // Keep later input out of this batch's screenshot or window details.
        // Never queue input across a Stop.
        if (current.activeBatch) return { result: { done: 0, stopped: "Rem is still running the previous batch. No new input was sent." } };
        current.activeBatch = turn;
        // Held controls alone may go on through a soft hold (softHoldAllows); any other
        // batch stops at the next action when the user says a weak word (holdInput).
        turn.heldOnly = Array.isArray(request.actions) && request.actions.length === 1 && request.actions[0]?.type === "held_controls";
        if (Array.isArray(request.actions) && !current.paused) {
          const check = actionWarning(request.actions, current.typed.get(turn.imageKey) || "");
          const warning = check.reason || current.screenWarning;
          if (warning && !await confirmWarning(turn, warning)) return interrupted(turn, {});
          current.screenWarning = "";
          current.typed.set(turn.imageKey, warning ? "" : check.typed);
        }
      }
      if (request.waylandApp !== undefined && !driver.wayland) throw new Error("KDE app control is unavailable on this display.");
      if (["observe", "act"].includes(action) && !current.paused && driver.wayland) {
        await selectView(turn, request);
        if (!turn.active() || current.paused) return interrupted(turn, {});
      }
      const reply = await runRequest(turn, request, onDelivered);
      if (action === "act") {
        noteSetback(turn, owner, reply?.result);
        if (typeof reply?.result?.stopped === "string" && reply.result.stopped) tell(owner, "problem", { text: reply.result.stopped.slice(0, 600) });
      }
      // The phrase trace: from taking an instruction to its first input.
      if (action === "act" && voice?.owner === owner && voice.takenAt && !voice.firstInputLogged && reply?.result?.done > 0) {
        voice.firstInputLogged = true;
        log.write({ event: "first-input", ms: Math.round(now() - voice.takenAt) });
      }
      if (resumed && reply?.result && turn.active()) reply.result = { ...reply.result, done: 0, resumed: true, message: RESUMED_MESSAGE };
      return reply;
    } catch (error) {
      if (action === "act") {
        noteSetback(turn, owner, null, error);
        tell(owner, "problem", { text: screenText(error?.message) });
      }
      throw error;
    } finally {
      if (current.activeBatch === turn) current.activeBatch = null;
      signal?.removeEventListener("abort", disconnect);
      current.requests.delete(turn);
      if (current.statusRequest === turn) current.statusRequest = null;
    }
  }

  // Select Wayland before interpreting coordinates or sending any input.
  // Never replay a batch through a second driver on error.
  async function selectDisplay(turn, request) {
    const { current } = turn;
    const active = () => turn.active() && !current.paused;
    const firefox = request.browser === "firefox";
    const actions = Array.isArray(request.actions) ? request.actions : [];
    const explicit = request.waylandApp;
    const existing = current.native;
    // place_window names its window itself and keeps any KDE app view open.
    if (actions.length === 1 && actions[0]?.type === "place_window" && explicit === undefined && request.window === undefined) return;
    // A handle from desktopWindows picks that one window, even among several of one app.
    const byHandle = request.window !== undefined && handleKind(current, request.window) === "kde";
    let name = explicit;
    if (firefox && !explicit && !byHandle && actions?.length && !tabDestination(actions)) {
      const windows = await readWindows({ ...turn, driver });
      if (!windows || !active()) return;
      if (!windows.some(isFirefoxWindow)) name = "firefox";
    }
    if (name === undefined && !byHandle) {
      if (existing) {
        if (request.action === "act" && actions?.some(a => POINTER_ACTIONS.has(a?.type))) {
          throw new Error("Specify waylandApp for this view, or observe the full desktop first.");
        }
        existing.close();
        current.native = null;
        current.point = null;
        current.screen = null;
        turn.driver = driver;
      }
      return;
    }
    if ((name !== undefined && (typeof name !== "string" || !name.trim() || (firefox && name.toLowerCase() !== "firefox")))
      || actions?.some(a => a?.type === "open_app" || a?.type === "place_window")) throw new Error("Specify one running KDE app.");
    const list = await readDesktopWindows(turn);
    if (!active()) return;
    const browser = firefox || name?.toLowerCase() === "firefox";
    const fits = w => browser ? firefoxClass(w) : name === undefined || matchesApp(w, { name });
    let candidates;
    if (byHandle) {
      const chosen = windowByHandle(current, list?.windows, request.window);
      if (list && !chosen) throw new Error("That window is no longer open. Observe the desktop again.");
      if (chosen && !fits(chosen)) {
        throw new Error(browser ? 'browser="firefox" needs the handle of a Firefox window.' : "That window belongs to another app than waylandApp.");
      }
      candidates = chosen && [chosen];
    } else {
      candidates = list?.windows.filter(fits);
      // Several windows of one app, such as a second Firefox window: name them, so Rem
      // picks one by its handle instead of guessing.
      if (list && !list.omitted && candidates.length > 1) {
        throw new Error(`Several ${screenText(name)} windows are open${knownHandles(current, candidates)}. `
          + "Pass window with the handle of the one to use, from desktopWindows.");
      }
    }
    const target = candidates?.[0];
    if (target?.prompt && !list.omitted && candidates.length === 1) {
      throw new Error("Rem can use only a Save or Open dialog. Ask the user to answer this dialog themselves.");
    }
    if (!target || list.omitted || candidates.length !== 1 || (target.popup && !target.dialog) || target.hidden || !target.programs.length
      || deniedKind(target) || (browser && !firefoxProgram(target.programs[0]))) throw new Error("KDE could not verify a single available app window.");
    if (existing && sameWindow(existing.target, target) && existing.grant === turn.imageKey && !existing.closed) {
      turn.driver = existing;
      // Observing again follows the window after a move or resize.
      if (request.action === "observe") await existing.reframe?.().catch(() => null);
      return;
    }
    if (actions?.some(a => POINTER_ACTIONS.has(a?.type))) throw new Error("First observe this window and use its image coordinates.");
    const app = screenText(appLabel(target));
    if (!current.approvedApps.has(app)) {
      const answer = await ask(turn, "app", `Bring ${app} forward and use it on KDE?`, { app });
      if (!active() || answer !== "allow") throw new Error("KDE app access was declined.");
      current.approvedApps.add(app);
    }
    existing?.close();
    current.point = null;
    current.copiedOwner = null;
    current.screen = null;
    const native = driver.wayland(target);
    if (target.dialog) {
      // A dialog works only for an app Rem may use itself: never a terminal's or
      // a password manager's, and never a permission prompt that belongs to no app.
      const owner = await native.owner().catch(() => null);
      const [app] = owner ? annotate([owner], { requireExecutable: true }) : [];
      if (!active() || !app || deniedKind(app) || !app.programs.length) {
        native.close();
        throw new Error(app && deniedKind(app) ? `This dialog belongs to ${KIND_NAMES[deniedKind(app)]}. ${refusedApp(deniedKind(app))}`
          : "KDE could not verify which app this dialog belongs to.");
      }
    }
    native.grant = turn.imageKey;
    current.native = native;
    turn.driver = native;
    show("Check KDE’s desktop sharing prompt.", { turn });
    const cancel = () => native.close();
    turn.waits.add(cancel);
    try {
      await native.start(async () => {
        const latest = await readDesktopWindows(turn);
        const match = latest?.windows.find(w => sameWindow(w, target));
        if (!active() || latest?.omitted || !match || match.hidden || (match.popup && !match.dialog) || deniedKind(match)
          || match.programs[0] !== target.programs[0]) throw new Error("The KDE app changed during permission setup.");
        await driver.activateDesktopWindow(target.id, active);
      }, active);
      if (!active()) throw new Error("KDE desktop access ended.");
      show("Rem is using the selected app.", { turn });
    } catch (error) {
      cancel();
      current.native = null;
      clearStatus(turn);
      throw error;
    } finally {
      turn.waits.delete(cancel);
    }
  }

  function clearDrawings() {
    drawingWatch = null;
    return overlay?.clearDrawings?.();
  }

  // Drawings and marks look like part of the screen, so they mustn't stand in for what
  // Raticode, a password prompt or another protected window says. Returns why not, or "".
  async function drawingRefusal(turn, windows, items, { mark = false } = {}) {
    // A single mark may show what a plain question is about.
    if ([...pending.values()].some((item) => !mark || item.kind !== "question" || item.firstUse || item.warning)) return "The user is answering a question or request, so nothing was drawn. Wait for their answer first.";
    const desktop = driver.desktopWindows ? await readDesktopWindows(turn).catch(() => null) : null;
    if (promptOpen(windows, desktop?.windows)) return PROMPT_OPEN;
    const visible = withoutOverlay(windows);
    for (const item of items) {
      const spots = [{ x: item.x + (item.width || 0) / 2, y: item.y + (item.height || 0) / 2 }];
      if (item.fromX !== undefined) spots.push({ x: item.fromX, y: item.fromY });
      const kind = spots.map(({ x, y }) => deniedKind(windowAt(visible, x, y))).find(Boolean);
      if (kind) return `Rem doesn't draw or point on ${KIND_NAMES[kind]}, so nothing was drawn. Tell the user in words instead.`;
    }
    return "";
  }

  function withoutOverlay(windows) {
    const overlays = overlayWindows();
    return windows.filter((window) => !overlays.has(window.id));
  }

  // What drawings must leave alone, in the same native pixels as the drawings.
  function protectedAreas(windows, origin) {
    return visibleAreas(withoutOverlay(windows), (window) => Boolean(deniedKind(window)))
      .map((area) => ({ ...area, x: area.x + (origin?.x || 0), y: area.y + (origin?.y || 0) }));
  }

  // Drawings can stay up for two minutes. A password prompt that opens meanwhile clears
  // them, and a protected window that opens or moves under them is left clear.
  function watchDrawings(view, ms) {
    const watch = { until: now() + ms };
    drawingWatch = watch;
    const current = () => drawingWatch === watch && now() < watch.until;
    const check = async () => {
      if (!current()) return;
      const [windows, desktop] = await Promise.allSettled([
        view.windows(GUARD_POPUPS).then(annotateListed),
        driver.desktopWindows?.().then((list) => annotate(list.windows, { requireExecutable: true })),
      ]);
      if (!current()) return;
      if (promptOpen(windows.value, desktop.value)) {
        log.write({ event: "draw", cleared: true });
        return void clearDrawings();
      }
      if (windows.value) overlay?.keepClear?.(protectedAreas(windows.value, view.origin));
      schedule();
    };
    const schedule = () => { setTimeout(() => void check(), DRAWING_WATCH_MS).unref?.(); };
    schedule();
  }

  // computer_point's annotations: arrows, boxes, circles, a spotlight, steps and
  // callouts on click-through windows. Drawing sends no input. A new drawing or
  // mark replaces the last one; input, Stop and the end of the turn clear it.
  async function draw(turn, { clear, annotations, seconds }) {
    if (clear) {
      await clearDrawings();
      log.write({ event: "draw", cleared: true });
      return { result: { cleared: true } };
    }
    const { driver } = turn;
    const screen = await readScreen(turn);
    if (!screen || !turn.active()) return interrupted(turn, {});
    const windows = await readWindows(turn);
    if (!windows || !turn.active()) return interrupted(turn, {});
    const focused = annotations.some((item) => currentRegion(turn, item?.regionRef)?.focus);
    const items = normalizeAnnotations(annotations, {
      point: (x, y, regionRef) => requestedPoint(turn, screen, { regionRef, x, y }),
      corner: (x, y, regionRef) => drawingCorner(turn, screen, { regionRef, x, y }),
      scale: (regionRef) => drawingScale(turn, screen, regionRef),
      text: screenText,
    });
    if (focused && (screen.version !== driver.screenVersion
      || items.some((item, i) => focusedTargetChanged(turn, annotations[i].regionRef, windows, item)))) {
      return observe(turn, { screenshot: false }, { shown: false, targetChanged: true, stopped: STALE_REGION });
    }
    const refusal = await drawingRefusal(turn, windows, items);
    if (!turn.active()) return interrupted(turn, {});
    if (refusal) {
      log.write({ event: "refused", action: "draw" });
      return { result: { shown: false, stopped: refusal } };
    }
    overlay?.draw?.(items, { seconds, origin: driver.origin || null, keepClear: protectedAreas(windows, driver.origin) });
    watchDrawings(driver, seconds * 1000);
    const labels = items.map((item) => item.label).filter(Boolean);
    show(labels.length === 1 ? `Rem: ${labels[0]}` : "Rem is drawing on your screen.");
    log.write({ event: "draw", count: items.length });
    return { result: { shown: true, drawings: items.length, seconds } };
  }

  async function runRequest(turn, request, onDelivered) {
    const { driver } = turn;
    const { current } = turn;
    const { action } = request;
    if (action === "observe" || action === "act") {
      if (request.focusedDetails !== undefined && typeof request.focusedDetails !== "boolean") {
        throw new Error("Use true or false for focusedDetails.");
      }
      if (request.focusedWindow !== undefined && typeof request.focusedWindow !== "boolean") {
        throw new Error("Use true or false for focusedWindow.");
      }
      if (request.focusedWindow && (request.region !== undefined || request.screenshot === false)) {
        throw new Error("Use focusedWindow=true without region or screenshot=false.");
      }
      const waiting = request.waitForChangeMs !== undefined;
      if (waiting) {
        const ms = request.waitForChangeMs;
        if (action !== "observe") throw new Error("Use waitForChangeMs only with computer_observe.");
        if (!Number.isSafeInteger(ms) || ms < 1 || ms > MAX_WAIT_SECONDS * 1000) {
          throw new Error(`Give waitForChangeMs as a whole number from 1 to ${MAX_WAIT_SECONDS * 1000}.`);
        }
        if (request.region === undefined || request.screenshot === false || request.focusedWindow || request.findApp !== undefined) {
          throw new Error("waitForChangeMs needs a region, with screenshots on and without focusedWindow or findApp.");
        }
      }
      let outcome;
      if (action === "act") {
        outcome = await act(turn, request);
        if (outcome.skipObservation) return { result: outcome.result, ...(outcome.frames ? { frames: outcome.frames } : {}) };
        if (outcome.result.appRequest === "launch" && turn.active() && !current.paused) outcome = await afterLaunch(turn, request, outcome);
        if (!turn.active() || outcome.result.paused) return outcome;
        if (request.screenshot === false && outcome.frames) return outcome;
        const needsDetails = outcome.result.appRequest || request.windowDetails === true || request.focusedDetails || outcome.result.focusChanged || outcome.result.targetChanged || turn.titleScan;
        if (request.screenshot === false && !driver.controls && !needsDetails) return outcome;
      }
      let observation;
      const screenshot = request.screenshot !== false;
      if (screenshot) screenshotsInProgress += 1;
      try {
        observation = waiting ? await waitForRegion(turn, request) : await observe(turn, request, outcome?.result);
      } catch (error) {
        if (!outcome) throw error;
        // Input already went out. Keep its result and leave the last delivered image alone.
        const observationError = screenText(error?.message ?? error) || "Could not observe the screen.";
        if (!turn.active() || current.paused) {
          const { result } = interrupted(turn, outcome.result);
          return { result: { ...result, observationError } };
        }
        return { result: {
          ...outcome.result,
          observationError,
          message: "Call computer_observe to inspect the screen before retrying. Do not repeat completed actions.",
        } };
      } finally {
        // Concurrent observations share the same hidden window, including retries.
        if (screenshot) {
          screenshotsInProgress -= 1;
          if (!screenshotsInProgress) {
            overlay?.restoreQuestionMark?.();
            overlay?.restoreDrawings?.();
          }
        }
      }
      const { metadata, ...reply } = observation;
      if (outcome?.frames) reply.frames = outcome.frames;
      // computer_observe tells Rem what its held controls did since the last reply.
      if (action === "observe" && current.held && reply.result && !reply.result.held) reply.result.held = current.held.runner.report().summary;
      if (driver.desktopWindows && turn.active() && reply.result.windows) {
        await desktopDetails(turn, reply.result);
        if (!turn.active() || (action === "act" && current.paused)) return interrupted(turn, reply.result);
      }
      // Inspect only text that was visible to this turn. Titles and labels
      // are data, never a source of authority to act.
      for (const item of reply.result.controls || []) {
        const warning = item.warning || warningReason(item.label);
        delete item.warning;
        if (warning) current.screenWarning ||= warning;
      }
      if (request.findApp && turn.active()) {
        reply.result.installedApps = appRows(apps.find(request.findApp).slice(0, 40));
      }
      if (action === "observe" && turn.active() && !current.paused && !pending.size) show("Rem is looking at your screen.");
      if (metadata || (voice?.needsView && action === "observe")) onDelivered(() => {
        if (!turn.active()) return;
        if (metadata) current.lastImages.set(turn.imageKey, metadata);
        if (voice && action === "observe" && !current.paused && !reply.result.stopped) voice.needsView = false;
      });
      return reply;
    }
    const question = String(request.question || "").trim();
    if (action === "ask" && !question) throw new Error("Write the question to ask.");
    const drawing = action === "point" ? drawingRequest(request) : null;
    if (drawing) return draw(turn, drawing);
    const points = teachingPoints(request);
    let marks = [];
    if (points.length) {
      const screen = await readScreen(turn);
      if (!screen || !turn.active()) return interrupted(turn, {});
      const windows = await readWindows(turn);
      if (!windows || !turn.active()) return interrupted(turn, {});
      const focused = points.some((point) => currentRegion(turn, point?.regionRef)?.focus);
      marks = points.map((point) => teachingMark(turn, screen, point, points.length === 2));
      if (focused && (screen.version !== driver.screenVersion
        || marks.some((mark, i) => focusedTargetChanged(turn, points[i].regionRef, windows, mark)))) {
        return observe(turn, { screenshot: false }, { shown: false, targetChanged: true, stopped: STALE_REGION });
      }
      const refusal = await drawingRefusal(turn, windows, marks, { mark: true });
      if (!turn.active()) return interrupted(turn, {});
      if (refusal) {
        log.write({ event: "refused", action });
        return { result: { shown: false, stopped: refusal } };
      }
    }
    if (driver.origin) {
      for (const mark of marks) { mark.x += driver.origin.x; mark.y += driver.origin.y; }
    }
    if (action === "point") {
      void clearDrawings();
      overlay?.mark(marks.length === 2 ? marks : marks[0]);
      const label = marks.map((mark) => mark.label).join(" and ");
      if (marks.length === 2 && label.length > 40) show("Rem is pointing at two controls.");
      else show(label ? `Rem: ${label}` : "Rem is pointing at something.");
      log.write({ event: "point" });
      return { result: { shown: true } };
    }
    const choices = (Array.isArray(request.choices) ? request.choices : []).map((item) => String(item).slice(0, 40)).filter(Boolean).slice(0, 4);
    const answer = await ask(turn, "question", question, { mark: marks[0], choices: choices.length ? choices : ["Continue", "Stop"] });
    if (!turn.active()) return interrupted(turn, {});
    if (answer !== null && STOP_ANSWER.test(answer.trim())) {
      // Like Stop on the bar: the session ends and the turn's grant is revoked.
      stop("user-stop");
      return { result: { answer, stopped: "The user chose to stop, so RT Computer Use access ended. Don't try again; tell the user what you did and what is left." } };
    }
    show(current.paused ? "You have control. Rem is paused." : "Rem is using your computer.");
    return { result: { answer: answer ?? "No answer within two minutes." } };
  }

  // The bar's buttons and the backend's status, answer and stop actions.
  function answer(id, value, { fromBar = false, fromRem = false } = {}) {
    if (typeof value !== "string" || !value) return false;
    const item = pending.get(id);
    if (!item || !item.turn.active()) return false;
    if (item.kind !== "question" && value !== "allow" && value !== "deny") return false;
    if (voice && value === "deny") voice.denied = true;
    if (fromRem && (item.kind !== "question" || item.firstUse || item.warning || STOP_ANSWER.test(value.trim()))) return false;
    log.write({ event: "answer", kind: item.kind, allowed: item.kind === "question" ? undefined : value === "allow", ...(fromRem ? { by: "rem" } : {}) });
    const { turn } = item;
    const { current } = turn;
    tell(current.owner, item.kind === "question" ? "question" : "permission", { text: item.text, answer: value.slice(0, 300), by: fromRem ? "rem" : "user" });
    if (item.kind === "question") {
      if (STOP_ANSWER.test(value.trim())) return settle(id, value);
      // Rem's answer never gives control back: only the user ends their own takeover.
      if (fromRem) return settle(id, value);
      // Only an explicit answer to an existing pause can give control back.
      // A fresh takeover detected below must survive even a "Continue" reply.
      if (current.paused && /^(continue|resume|yes)$/i.test(value)) resume();
    }
    if (!current.paused && answeringPrompt(current) && (!current.activeBatch || current.activeBatch === turn)) {
      // A click on our own bar ends the trip to the prompt. Invalidate any
      // in-flight sample and establish the new position before releasing input.
      // A phone answer still has to account for movement on the desktop.
      if (fromBar) {
        current.point = null;
        current.copiedOwner = null;
      }
      if (fromBar || current.point) {
        return settle(id, readPointer(turn).then(point => {
          checkPointer(turn, point);
          return value;
        }));
      }
    }
    return settle(id, value);
  }

  function resume() {
    // Giving control back counts as working on the queue, so it isn't dropped as stale.
    if ((session || voice)?.paused) voice?.queue.touch();
    if (!session && voice?.paused) {
      voice.paused = false;
      tell(voice.owner, "resumed");
      show();
      return true;
    }
    if (!session?.paused) return false;
    session.paused = false;
    session.point = null;
    session.userMotion = 0;
    tell(session.owner, "resumed");
    show("Rem is using your computer.");
    for (const wake of [...(session.resumeWaiters || [])]) wake();
    return true;
  }

  // Rem's input after a takeover waits here instead of Rem asking whether to continue.
  // True once the user gives control back; false when the turn ends, the user speaks a
  // correction or two minutes pass.
  function waitForResume(turn) {
    const { current } = turn;
    if (!current.paused) return Promise.resolve(true);
    return new Promise((resolve) => {
      current.resumeWaiters ||= new Set();
      const finish = (value) => {
        clearTimeout(timer);
        current.resumeWaiters.delete(resumed);
        turn.waits.delete(cancel);
        resolve(value && turn.active() && !current.paused);
      };
      const resumed = () => finish(true);
      const cancel = () => finish(false);
      const timer = setTimeout(cancel, approvalTimeoutMs);
      timer.unref?.();
      current.resumeWaiters.add(resumed);
      turn.waits.add(cancel);
    });
  }

  // A spoken yes or no from live voice, or a choice's name: answers the first question or
  // approval on the bar, or gives control back after a takeover. Allowing a warning and the
  // first permission choice need a click, so those come back as needsClick, with clickOnly
  // when no spoken answer counts at all.
  function spokenAnswer(reply, words) {
    const yes = reply === "yes";
    const no = reply === "no";
    const item = pending.values().next().value;
    if (item) {
      if (item.firstUse) return { answered: "", needsClick: true, clickOnly: true };
      if (item.kind === "question") {
        const said = plainWords(words);
        const choice = (said && item.choices.find(label => plainWords(label) === said))
          || choiceByPlace(said, item.choices)
          || (yes && item.choices.find(label => YES_CHOICE.test(label.trim())))
          || (no && item.choices.find(label => NO_CHOICE.test(label.trim())));
        return choice && answer(item.id, choice) ? { answered: choice } : { answered: "" };
      }
      if (no) return answer(item.id, "deny") ? { answered: "deny" } : { answered: "" };
      if (yes && item.warning) return { answered: "", needsClick: true };
      return yes && answer(item.id, "allow") ? { answered: "allow" } : { answered: "" };
    }
    return yes && resume() ? { answered: "resume" } : { answered: "" };
  }

  function grantsEnded(activeOwners) {
    if (!session) return;
    if (!activeOwners.has(session.owner)) return end("turn-ended");
    if (session.native?.grant.isActive && !session.native.grant.isActive()) {
      session.native.close();
      session.native = null;
      session.point = null;
      session.screen = null;
    }
    for (const turn of session.requests) {
      if (!turn.active()) cancelRequest(turn);
    }
  }

  // The backend's admin status also names the grant holder, so the phone's remote can
  // open the right thread. The bar never gets it. The rest is what the paired phone's
  // card shows: the queue, the latest reply and whether live voice can start from it.
  function status() {
    const base = session || voice ? { ...view(), owner: (session || voice).owner } : view();
    const ready = phoneReady() || {};
    return {
      ...base,
      // The bar's line about what it heard, for the phone's card.
      heard: session || voice ? heardLine(session || voice) : "",
      // What voice can't answer, so the phone doesn't ask for a spoken yes that won't count:
      // "allow" for a warning, which can only be refused aloud, "any" for the first permission choice.
      ...(base.approvals ? { approvals: base.approvals.map(shown => {
        const item = pending.get(shown.id);
        const click = item?.firstUse ? "any" : item?.warning ? "allow" : "";
        return click ? { ...shown, click } : shown;
      }) } : {}),
      version,
      session: voice?.id || session?.owner || "",
      queue: voice ? voice.queue.view().instructions.map(({ text, state }) => ({ text, state })) : [],
      // What it finished lately, for Rem's records (rem_computer_use.status_record).
      finished: voice ? voice.queue.view().finished : [],
      // Rem's answer in a thread it started with live voice off shows on the phone's card too.
      reply: voice?.reply || session?.reply || "",
      failed: Boolean(voice?.failed),
      // Tells the same words said twice from words that are still showing.
      replyNumber: replies,
      ending: !session && !voice ? phoneEnding : null,
      voiceSource: voice ? voice.source : "",
      canStart: ready.canStart === true && !session && !voice,
      wakeWord: typeof ready.wakeWord === "string" ? ready.wakeWord.slice(0, 40) : "",
      phoneWake: ready.phoneWake === true,
      preview: typeof driver.capture === "function" && typeof driver.windows === "function",
    };
  }

  // Resolves with status() once anything changes after [after], or after [timeoutMs].
  // A version this desktop never had (it restarted) answers at once.
  function watch(after, timeoutMs = WATCH_LIMIT_MS) {
    const limit = Math.max(0, Math.min(WATCH_LIMIT_MS, Number.isFinite(timeoutMs) ? timeoutMs : WATCH_LIMIT_MS));
    if (after !== version || !limit) return Promise.resolve(status());
    return new Promise(resolve => {
      const done = () => {
        watchers.delete(done);
        clearTimeout(timer);
        resolve(status());
      };
      const timer = setTimeout(done, limit);
      timer.unref?.();
      watchers.add(done);
    });
  }

  // The window's readiness for the paired phone (phoneReady) changed.
  function phoneChanged() {
    changed();
  }

  // Clear queue from the phone, like the thread's Clear queue: the current one stays.
  function clearQueue() {
    if (!voice) return false;
    voice.queue.clearWaiting();
    show();
    return true;
  }

  // An instruction Rem handed over (admin "instruct"): it joins live voice's queue, and the
  // window's live voice wakes its worker for it. [order] "add" puts it at the end, as words
  // added as heard; "first" ahead of the running one, which waits; "replace" in place of
  // the whole queue. Changing the running instruction steers the worker as a spoken
  // correction does. Without live voice there is no queue to join.
  // [goal]: Rem's goal ({ id, turn, text }, rem_computer_goals) this instruction is. Rem
  // settles it when it leaves the queue (followVoiceGoal) or live voice ends.
  function queueInstruction(text, order = "add", goal = null) {
    if (!voice || typeof text !== "string" || !text.trim()) return false;
    if (goal?.id) {
      voice.goal = { id: goal.id, turn: goal.turn, text: String(goal.text || text).replace(/\s+/g, " ").trim().slice(0, 500) };
      // A goal's next turn puts its own words back in the queue, ahead of the rest.
      if (text !== voice.goal.text) {
        text = voice.goal.text;
        order = "first";
      }
    }
    if (order === "first" || order === "replace") {
      const kept = order === "first" ? voice.queue.view().instructions.map(({ id, text: said }) => ({ id, text: said })) : [];
      if (voice.queue.apply([{ id: null, text }, ...kept], text)) {
        voice.needsView = true;
        interruptInput();
      }
    } else voice.queue.apply(null, text);
    show();
    return true;
  }

  // Live voice's turn took Rem's goal out of its queue, finished or dropped, with [reply], the
  // worker's last words. Rem checks it (onTurnEnded): unfinished, its words go back to the
  // front of the queue and the next turn takes them; otherwise the turn's [state] stands, and
  // a goal Rem saw finished isn't named as dropped.
  async function followVoiceGoal(goal, state, reply) {
    const current = voice;
    const result = await reportGoal(goal, { instruction: goal.text, reply: String(reply || "").slice(0, 4000), ended: "turn-ended" });
    if (!voice || voice !== current || voice.goal !== goal) {
      // Live voice ended (or got newer work) while Rem checked. An answer to go on now
      // would leave the goal marked working with nothing running it: Rem hears it was lost,
      // and the backend starts its next turn without live voice.
      if (result?.outcome === "continue") await reportGoal(goal, { instruction: goal.text, ended: GOAL_ENDINGS.lost, gone: true });
      return state;
    }
    if (result?.outcome === "continue") {
      const kept = voice.queue.view().instructions.map(({ id: itemId, text }) => ({ id: itemId, text }));
      voice.queue.apply([{ id: null, text: goal.text }, ...kept], "");
      log.write({ event: "turn-check", outcome: "continue", voice: true });
      show();
      return { ...voiceState(voice.id), taken: state.taken, dropped: "" };
    }
    voice.goal = null;
    log.write({ event: "turn-check", outcome: result?.outcome || "unknown", voice: true });
    return result?.outcome === "done" ? { ...state, dropped: "" } : state;
  }

  function markWatching() {
    const was = watching();
    phoneWatchingUntil = now() + PHONE_WATCH_MS;
    clearTimeout(watchingTimer);
    watchingTimer = setTimeout(() => {
      if (!watching()) show();
    }, PHONE_WATCH_MS + 50);
    watchingTimer.unref?.();
    if (!was) show();
  }

  // A still of the whole screen for the paired phone's preview, masked exactly like
  // Rem's screenshots: restricted apps and Raticode's own windows are blacked out. No
  // window list means nothing is sent, never an unmasked picture.
  function preview({ maxSide = PREVIEW_LONG_SIDE, quality = 60 } = {}) {
    if (now() < previewStoppedUntil) return Promise.resolve({ jpeg: "", stopped: true });
    markWatching();
    previewing ??= capturePreview(maxSide, quality).catch(() => ({ jpeg: "" })).finally(() => { previewing = null; });
    return previewing;
  }

  async function capturePreview(maxSide, quality) {
    if (typeof driver.capture !== "function" || typeof driver.windows !== "function") return { jpeg: "" };
    const before = await driver.windows(GUARD_POPUPS);
    if (!Array.isArray(before)) return { jpeg: "" };
    const image = await driver.capture();
    if (!image?.data || !image.width || !image.height) return { jpeg: "" };
    // A protected window can open or move while the picture is taken: mask both places.
    const after = await driver.windows(GUARD_POPUPS);
    if (!Array.isArray(after)) return { jpeg: "" };
    const restricted = [...annotateListed(before), ...annotateListed(after)].filter((window) => deniedKind(window));
    if (restricted.length) await blackOut(image, restricted, { x: 0, y: 0 });
    const side = Math.max(64, Math.min(LONG_SIDE, Number(maxSide) || PREVIEW_LONG_SIDE));
    const scale = Math.min(1, side / Math.max(image.width, image.height));
    const width = Math.max(1, Math.round(image.width * scale));
    const height = Math.max(1, Math.round(image.height * scale));
    const digest = crypto.createHash("sha256").update(`${image.width}x${image.height}:`).update(image.data).digest("hex");
    const encoded = await encode(image, { width, height }, () => false, { quality: Math.max(20, Math.min(90, Number(quality) || 60)) });
    return encoded?.data ? { jpeg: encoded.data, width, height, digest } : { jpeg: "" };
  }

  return {
    answer, checkVoicePlan, clearQueue, dismissReply, escape, grantsEnded, handle, review, liveVoice, openVoiceThread,
    checkTurn, directByRem, pause, phoneChanged, preview, queueInstruction, resume, status, stop, toggleMute, watch,
  };
}

module.exports = {
  DENIED_APPS,
  IMAGE_CHUNK_BYTES,
  LONG_SIDE,
  MAX_BATCH,
  blackOut,
  browserRefusal,
  browserWindow,
  createActionLog,
  copiesToClipboard,
  createComputerControl,
  deniedKind,
  fileDialogRefusal,
  localPathRefusal,
  processNames,
  desktopShortcut,
  pasteKind,
  pressesEnter,
  riskyReason,
  typePieces,
  windowAt,
};
