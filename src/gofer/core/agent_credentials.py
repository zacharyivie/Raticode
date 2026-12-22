"""The folders Raticode keeps credentials in, which no agent may read or change.

Every kind of run hides the same list: Claude Code turns and workflow steps through
their sandbox and Read/Edit deny rules (``gofer.ui.claude_sandbox``), Codex runs
through a Codex permission profile (``gofer.core.codex_sandbox``), and providers with
no sandbox of their own through a mount namespace that covers each folder
(``gofer.core.credential_mask``).

- ``devices``: paired phone and desktop keys.
- ``browser-grants``: sites the user shared with Rem's browser tabs.
- ``computer-grants``: each chat turn's RT Computer Use grant file
  (``gofer.ui.computer_tools``). A bubblewrap-masked command holding a Computer grant
  gets its own grant file back, read-only, since its tool server runs inside the mask.
- ``provider-configs``: the files that hand a provider its MCP servers, with Raticode's
  tool tokens and the keys read from workflow secrets (``gofer.core.provider_configs``).
  Claude Code's sandbox hides it from the turn whose file it is too; a bubblewrap-masked
  command gets its own folder back, read-only, since the CLI runs inside the mask.
- ``<provider>-accounts``: each Claude Code, Codex or Grok account's own config folder,
  with its sign-in. A Claude Code account's ``settings.json`` is that account's "user"
  settings, so a hook written there would run outside every sandbox, and a Codex
  account's ``config.toml`` can name programs Codex starts.
- A headless backend's secrets folder (``--secrets-dir`` or systemd's
  ``$CREDENTIALS_DIRECTORY``): the Jev key and workflow secrets.

A CLI still reads its own account folder: it runs outside its sandbox. Only the
commands and file tools the agent drives lose them.

Sandboxed turns lose the home folder's credential stores and browser sign-ins too
(``secret_paths``): the user's Firefox-family, Thunderbird and Chromium-family profiles,
found by their contents as well as by name (``found_profiles``, which also finds the
Chromium and single Gecko profiles tools keep in the cache and data folders), the cookies,
storage and browser-mode profiles in the desktop app's own Electron profile, and the
sign-ins in code editors' profiles (Cursor and the VS Code family), and apps' sign-ins
(``APP_SIGN_IN_PATHS``: Steam, Prism Launcher, the Minecraft launcher, KDE Connect and
GSConnect). Each is hidden where
the home folder keeps it and where ``XDG_CONFIG_HOME``, ``XDG_DATA_HOME`` or the tool's
own variable (``GNUPGHOME``, ``KUBECONFIG`` and the rest of ``TOOL_SECRET_FOLDERS`` and
``TOOL_SECRET_FILES``) moves it.

They lose the key files in the user's other projects too (``other_project_key_files``):
each file whose name ``KEY_MATERIAL_NAME`` matches (``.env``, keys, certificates and
sign-in files, but not ``.env.example`` or another template, and not a ``.pem`` that
holds only public certificates: ``public_by_contents``) in Rem's project folders, the folders beside
them and the home folder's Documents, Downloads and Desktop folders, outside the turn's
own project, worktree and scratch folder. In those personal folders a downloaded AWS
access key CSV or Google service-account JSON is found by its contents under any name
(``key_file_contents``). Rem's file guard holds back files by the same pattern, and
a phone asking for one of them, or for such a downloaded key, is locked
(``gofer.ui.rem_home.secret_file``).
"""

from __future__ import annotations

import fnmatch
import glob
import logging
import os
import re
import stat
import sys
import threading
import time
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import IO

from gofer.utils.paths import get_data_dir

logger = logging.getLogger(__name__)

# Credential stores in the user's home, relative to it, whose every file is a secret.
# The one list behind the sandboxes (HOME_SECRET_PATHS), the phone lock
# (rem_home.SECRET_HOME) and Rem's file guard (rem_home.SENSITIVE_HOME), which all
# follow them where the environment moves them too (relocated_secret_paths).
HOME_CREDENTIAL_STORES = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".password-store",
    ".config/gcloud",
    ".config/gh",
    ".local/share/keyrings",
    # KDE Wallet's wallets.
    ".local/share/kwalletd",
    ".netrc",
    ".pgpass",
    ".git-credentials",
    ".config/git/credentials",
    ".npmrc",
    ".pypirc",
    # macOS: the login keychains.
    "Library/Keychains",
    # Windows: saved credentials, DPAPI keys and the credential vault.
    "AppData/Local/Microsoft/Credentials",
    "AppData/Roaming/Microsoft/Credentials",
    "AppData/Roaming/Microsoft/Protect",
    "AppData/Local/Microsoft/Vault",
)

# Steam's folders on Linux (native, Debian's package and Flatpak) and macOS, and what in
# each one holds the sign-in: the remembered-login token (local.vdf, config/config.vdf),
# the accounts (config/loginusers.vdf), the Steam Guard sentry files (ssfn*) and the store
# and community pages' Chromium profile, with their cookies (config/htmlcache). On Windows
# Steam is outside the home folder; its token and Chromium profile are in AppData/Local.
STEAM_FOLDERS = (
    ".local/share/Steam",
    ".steam/debian-installation",
    ".var/app/com.valvesoftware.Steam/.local/share/Steam",
    "Library/Application Support/Steam",
)
STEAM_SIGN_INS = (
    "local.vdf",
    "ssfn*",
    "config/loginusers.vdf",
    "config/config.vdf",
    "config/htmlcache",
)

# Prism Launcher's folders on Linux (native and Flatpak), macOS and Windows; each keeps the
# Microsoft accounts' tokens in accounts.json.
PRISM_LAUNCHER_FOLDERS = (
    ".local/share/PrismLauncher",
    ".var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher",
    "Library/Application Support/PrismLauncher",
    "AppData/Roaming/PrismLauncher",
)

# The Minecraft launcher's folders on Linux (native and Flatpak), macOS and Windows, and
# its sign-in files: launcher_accounts.json and the Microsoft Store build's
# launcher_accounts_microsoft_store.json, and the Microsoft account's tokens
# (launcher_msa_credentials.bin and the like).
MINECRAFT_FOLDERS = (
    ".minecraft",
    ".var/app/com.mojang.Minecraft/.minecraft",
    "Library/Application Support/minecraft",
    "AppData/Roaming/.minecraft",
)
MINECRAFT_SIGN_INS = ("launcher_accounts*.json", "launcher_msa_credentials*")

# Apps' sign-ins in the home folder, relative to it. Names may hold "*"; secret_paths
# lists the files such a name matches. Entries in ~/.config or ~/.local/share follow
# XDG_CONFIG_HOME and XDG_DATA_HOME too (relocated_secret_paths).
APP_SIGN_IN_PATHS = (
    *(f"{folder}/{name}" for folder in STEAM_FOLDERS for name in STEAM_SIGN_INS),
    "AppData/Local/Steam/local.vdf",
    "AppData/Local/Steam/htmlcache",
    *(f"{folder}/accounts.json" for folder in PRISM_LAUNCHER_FOLDERS),
    *(f"{folder}/{name}" for folder in MINECRAFT_FOLDERS for name in MINECRAFT_SIGN_INS),
    # The key KDE Connect proves this computer to the paired phones with, in Qt's config
    # folder on Linux, macOS and Windows, and GSConnect's (GNOME's KDE Connect), which its
    # service names $XDG_CONFIG_HOME/gsconnect/private.pem.
    ".config/kdeconnect/privateKey.pem",
    "Library/Preferences/kdeconnect/privateKey.pem",
    "AppData/Local/kdeconnect/privateKey.pem",
    ".config/gsconnect/private.pem",
)

# Credential stores and apps' sign-ins in the user's home that an unattended agent's
# commands have no reason to read. Paths that don't exist on this computer are skipped,
# so one list serves every platform; an entry with "*" stands for the files it matches
# (secret_paths). Rem's own attended turns keep them: the user may ask a turn to push
# with their SSH key.
HOME_SECRET_PATHS = (
    *(f"~/{store}" for store in HOME_CREDENTIAL_STORES),
    # The coding agents' own sign-ins.
    "~/.claude",
    "~/.claude.json",
    "~/.codex/auth.json",
    # Cursor, Antigravity (Gemini), Copilot and OpenCode sign-ins. Each is inside that
    # provider's own state folder, so its own write-limited turns keep it (home_secrets).
    "~/.config/cursor/auth.json",
    "~/.gemini/oauth_creds.json",
    "~/.copilot/config.json",
    "~/.config/github-copilot",
    "~/.local/share/opencode/auth.json",
    # The key adb uses to reach the user's paired Android devices.
    "~/.android/adbkey",
    # Grok's default sign-in and its MCP servers' OAuth tokens.
    "~/.grok/auth.json",
    "~/.grok/mcp_credentials.json",
    # Docker's registry sign-ins; the rest of ~/.docker is ordinary config.
    "~/.docker/config.json",
    # The key Ollama signs its requests to ollama.com with, as the user.
    "~/.ollama/id_ed25519",
    # Steam's, the Minecraft launchers' and KDE Connect's sign-ins.
    *(f"~/{path}" for path in APP_SIGN_IN_PATHS),
)

# Each XDG variable's default folder in the home folder. A program that follows one keeps
# its files where the variable says when it is set to an absolute path.
XDG_DEFAULTS = {
    "XDG_CONFIG_HOME": ".config",
    "XDG_DATA_HOME": ".local/share",
    "XDG_STATE_HOME": ".local/state",
    "XDG_CACHE_HOME": ".cache",
}

# The XDG variables the credential stores and browser profiles follow. Each entry of
# HOME_SECRET_PATHS and BROWSER_PROFILE_PATHS in one of their default folders (gh, git's
# credentials, the keyrings, KDE Wallet, the coding agents' sign-ins, Firefox and the
# Chromium family) is hidden both there and where the variable moves that folder.
XDG_SECRET_VARIABLES = ("XDG_CONFIG_HOME", "XDG_DATA_HOME")

# Variables a tool reads its credential folder from, in place of its folder in the home
# folder, with the file in it that holds the secrets ("" for the whole folder).
TOOL_SECRET_FOLDERS = {
    "GH_CONFIG_DIR": "",
    "GNUPGHOME": "",
    "CLOUDSDK_CONFIG": "",
    "PASSWORD_STORE_DIR": "",
    "DOCKER_CONFIG": "config.json",
    "ANDROID_USER_HOME": "adbkey",
}

# Variables that name credential files themselves. KUBECONFIG is a list of them, split
# by the platform's path separator.
TOOL_SECRET_FILES = ("AWS_SHARED_CREDENTIALS_FILE", "AWS_CONFIG_FILE", "KUBECONFIG")
LIST_VARIABLES = frozenset({"KUBECONFIG"})

# The desktop app's Electron profile folder (its userData path), which Electron passes
# to the backend it starts. A backend started some other way has none.
ELECTRON_PROFILE_ENV = "GOFER_ELECTRON_USER_DATA"

# The names Electron gives the desktop app's profile folder by default, inside the
# platform's app-data folder: the packaged app's product name, the package name a
# development checkout runs under, and earlier brands' product names, whose profiles the
# app keeps using (frontend/electron/brand-compat.json). A backend Electron didn't start,
# such as the trigger scheduler Start at login runs, the CLI or a headless server, still
# hides the sign-ins in these.
ELECTRON_PROFILE_NAMES = ("Raticode", "gofer-flow-ui", "Taskurotta", "Murina Code")

# What in the Electron profile holds site sign-ins: Raticode (chromium)'s cookies and
# storage, each tab partition's, and the profiles of Raticode's Firefox, Chrome, Edge and
# gecko browser modes. Names may end in "*". Its logs/ and settings stay readable.
# Chromium keeps the default session's cookies in Network/ since version 96.
ELECTRON_PROFILE_SECRETS = (
    "Cookies",
    "Cookies-journal",
    "Network",
    "Service Worker",
    "SharedStorage",
    "Partitions",
    "firefox-profile*",
    "chrome-profile",
    "edge-profile",
    "gecko",
    "Local Storage",
    "Session Storage",
    "IndexedDB",
    "WebStorage",
)

# Code editors built on VS Code, by the name of their profile folder in the platform's
# app-data folder (electron_app_data): Cursor, VS Code and its Insiders build, VSCodium,
# Windsurf and the Antigravity editor. cursor-agent keeps its own sign-in in ~/.cursor and
# ~/.config/cursor, not in the editor's ~/.config/Cursor.
EDITOR_PROFILE_NAMES = ("Cursor", "Code", "Code - Insiders", "VSCodium", "Windsurf", "Antigravity")

# What in a code editor's profile holds sign-ins: its state database, where Cursor keeps
# its sign-in token and the editors keep their extensions' secrets, with SQLite's files
# beside it, and the editor's Electron storage. Settings, keybindings and extensions stay
# readable.
EDITOR_PROFILE_SECRETS = (
    "User/globalStorage/state.vscdb",
    "User/globalStorage/state.vscdb.backup",
    "User/globalStorage/state.vscdb-wal",
    "User/globalStorage/state.vscdb-shm",
    *ELECTRON_PROFILE_SECRETS,
)

# The app-data folders electron_app_data names by default on Linux, macOS and Windows,
# relative to the home folder.
HOME_APP_DATA_FOLDERS = (
    ".config",
    "Library/Application Support",
    "AppData/Roaming",
    "AppData/Local",
)

# The folders apps keep caches and data in, relative to the home folder, on Linux, macOS
# and Windows, which found_profiles searches as well: tools such as chrome-devtools-mcp and
# Playwright's MCP server keep a Chromium profile in ~/.cache. On Linux XDG_CACHE_HOME and
# XDG_DATA_HOME are searched too when set (cache_and_data_folders).
LINUX_CACHE_AND_DATA_FOLDERS = (".cache", ".local/share")
MACOS_CACHE_FOLDER = "Library/Caches"
WINDOWS_CACHE_FOLDER = ".cache"

# What makes a folder in a search folder an Electron or Chromium profile, whatever the
# app is called: its cookies (in Network/ since Chromium 96), its site storage, the
# Local State Chromium keeps beside its Default/ profile, or that profile's cookies when
# a tool made the folder without a Local State. found_profiles looks for these.
PROFILE_MARKERS = (
    "Cookies",
    "Network/Cookies",
    "Local Storage",
    "Local State",
    "Default/Cookies",
    "Default/Network/Cookies",
)

# What makes one a VS Code-family editor's profile, whatever the editor is called.
EDITOR_PROFILE_MARKER = "User/globalStorage/state.vscdb"

# What else a Chromium-based profile keeps sign-ins in: Local State (on Windows the key
# its cookies and passwords are encrypted with), saved passwords (Login Data) and saved
# cards and form entries (Web Data), each with its SQLite journal.
CHROMIUM_PROFILE_SECRETS = ("Local State", "Login Data*", "Web Data*")

# The folders inside a Chromium profile that hold one person's profile each.
CHROMIUM_PERSON_FOLDERS = ("Default", "Profile *")

# Flatpak apps' config folders, relative to the home folder (Linux only).
FLATPAK_CONFIG_FOLDERS = ".var/app/*/config"

# Flatpak apps' own home folders, relative to the home folder (Linux only), where an app
# such as LibreWolf or Thunderbird keeps its hidden profile folder.
FLATPAK_APP_FOLDERS = ".var/app/*"

# What makes a folder a Gecko browser's or mail app's profile root, whatever it is called:
# the profiles.ini Firefox, LibreWolf, Waterfox, Zen, Floorp, Thunderbird and Betterbird
# keep beside their profiles. The whole folder is hidden, as ~/.mozilla/firefox is.
GECKO_PROFILE_MARKER = "profiles.ini"

# What makes a folder a single Gecko profile with no profiles.ini beside it, as
# firefox -profile, geckodriver and Selenium make: the key its saved passwords are
# encrypted with, or its cookies. Only its sign-ins are hidden (GECKO_SINGLE_SECRETS),
# as a Chromium profile's are: that key, the saved passwords, the cookies, the open tabs
# session restore keeps (with their cookies and form text), each site's localStorage and
# IndexedDB (storage/, and webappsstore.sqlite from older versions), saved form entries
# and the Firefox Account sign-in. prefs.js, extensions and the rest stay readable.
GECKO_SINGLE_MARKERS = ("key4.db", "cookies.sqlite")
GECKO_SINGLE_SECRETS = (
    "key4.db",
    "logins.json",
    "cookies.sqlite*",
    "sessionstore.jsonlz4",
    "sessionstore-backups",
    "storage",
    "webappsstore.sqlite*",
    "formhistory.sqlite*",
    "signedInUser.json",
)

# The user's own browsers' profile folders, with their cookies and saved passwords, on
# Linux (native, snap and Flatpak), macOS and Windows. Entries may end in "*"; paths
# that don't exist are skipped.
BROWSER_PROFILE_PATHS = (
    # Firefox. Firefox 147 and later keep new profiles in ~/.config/mozilla.
    "~/.mozilla/firefox",
    "~/.config/mozilla/firefox",
    "~/snap/firefox/common/.mozilla/firefox",
    # Raticode's Firefox mode with snap's Firefox, which can't read hidden folders.
    "~/snap/firefox/common/raticode-profile",
    "~/.var/app/org.mozilla.firefox/.mozilla/firefox",
    "~/.var/app/org.mozilla.firefox/config/mozilla/firefox",
    "~/Library/Application Support/Firefox",
    "~/AppData/Roaming/Mozilla",
    # Thunderbird. Its macOS folder is outside Application Support, where found_profiles
    # doesn't look, and the snap's is outside the home folder's hidden folders.
    "~/.thunderbird",
    "~/snap/thunderbird/common/.thunderbird",
    "~/.var/app/org.mozilla.Thunderbird/.thunderbird",
    "~/Library/Thunderbird",
    "~/AppData/Roaming/Thunderbird",
    # Chrome, Chromium, Brave, Edge and Vivaldi, with their beta and dev channels.
    "~/.config/google-chrome*",
    "~/.config/chromium",
    "~/.config/BraveSoftware",
    "~/.config/microsoft-edge*",
    "~/.config/vivaldi*",
    "~/snap/chromium/common/chromium",
    "~/snap/brave/*/.config/BraveSoftware",
    "~/.var/app/com.google.Chrome/config/google-chrome*",
    "~/.var/app/org.chromium.Chromium/config/chromium",
    "~/.var/app/com.brave.Browser/config/BraveSoftware",
    "~/.var/app/com.microsoft.Edge/config/microsoft-edge*",
    "~/.var/app/com.vivaldi.Vivaldi/config/vivaldi*",
    "~/Library/Application Support/Google/Chrome*",
    "~/Library/Application Support/Chromium",
    "~/Library/Application Support/BraveSoftware",
    "~/Library/Application Support/Microsoft Edge*",
    "~/Library/Application Support/Vivaldi",
    "~/AppData/Local/Google/Chrome*",
    "~/AppData/Local/Chromium",
    "~/AppData/Local/BraveSoftware",
    "~/AppData/Local/Microsoft/Edge*",
    "~/AppData/Local/Vivaldi",
)


def _existing(base: str, pattern: str) -> list[Path]:
    """The paths ``pattern`` names in the folder ``base`` that exist; "*" is any name.

    ``base`` is taken as written, so a "[" or "?" in a home or profile folder's name
    doesn't make its entries look missing: it is escaped only when ``pattern`` is globbed.
    """
    if "*" not in pattern:
        path = os.path.join(base, pattern)
        return [Path(path)] if os.path.lexists(path) else []
    return [Path(path) for path in sorted(glob.glob(os.path.join(glob.escape(base), pattern)))]


def electron_app_data() -> list[Path]:
    """The folders Electron makes its default profile folders in, on this platform.

    On Linux that is ``$XDG_CONFIG_HOME``, and ``~/.config`` too: the backend's own
    environment can name another config folder than the desktop app had. On Windows it
    is ``AppData/Roaming``, then ``AppData/Local``, where Chromium-based apps keep theirs.
    """
    if sys.platform == "win32":
        return [
            Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"),
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"),
        ]
    if sys.platform == "darwin":
        return [Path.home() / "Library" / "Application Support"]
    folders = [Path.home() / ".config"]
    configured = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if os.path.isabs(configured):
        folders.insert(0, Path(configured))
    return folders


def electron_profiles(electron_profile: str | None = None) -> list[str]:
    """The desktop app's Electron profile folders this backend hides the sign-ins in.

    ``electron_profile``, which defaults to the folder Electron passed in
    ``ELECTRON_PROFILE_ENV``, and always the default profile folders
    (``ELECTRON_PROFILE_NAMES``), so a backend Electron didn't start hides them too.
    """
    if electron_profile is None:
        electron_profile = os.environ.get(ELECTRON_PROFILE_ENV, "")
    profiles: list[str] = []
    if electron_profile.strip():
        profiles.append(os.path.abspath(os.path.expanduser(electron_profile)))
    for app_data in electron_app_data():
        for name in ELECTRON_PROFILE_NAMES:
            default = os.path.join(os.path.abspath(app_data), name)
            if default not in profiles:
                profiles.append(default)
    return profiles


def editor_profiles() -> list[str]:
    """The code editors' profile folders (``EDITOR_PROFILE_NAMES``) in this platform's
    app-data folders, whether or not they exist."""
    return [
        os.path.join(os.path.abspath(app_data), name)
        for app_data in electron_app_data()
        for name in EDITOR_PROFILE_NAMES
    ]


def cache_and_data_folders() -> list[Path]:
    """The folders apps keep caches and data in, on this platform: ``~/.cache``,
    ``~/.local/share`` and ``$XDG_CACHE_HOME`` and ``$XDG_DATA_HOME`` when set to absolute
    paths on Linux, ``~/Library/Caches`` on macOS and ``~/.cache`` on Windows."""
    home = Path.home()
    if sys.platform == "win32":
        return [home / WINDOWS_CACHE_FOLDER]
    if sys.platform == "darwin":
        return [home / MACOS_CACHE_FOLDER]
    folders = [home / folder for folder in LINUX_CACHE_AND_DATA_FOLDERS]
    for name in ("XDG_CACHE_HOME", "XDG_DATA_HOME"):
        configured = _absolute(os.environ.get(name, "").strip())
        if configured is not None:
            folders.append(configured)
    return folders


def profile_search_folders() -> list[Path]:
    """The folders ``found_profiles`` looks in: each of ``electron_app_data``, on Linux
    each Flatpak app's config folder (``FLATPAK_CONFIG_FOLDERS``), and each of
    ``cache_and_data_folders``, once each."""
    folders = electron_app_data()
    if sys.platform not in {"win32", "darwin"}:
        folders += _existing(str(Path.home()), FLATPAK_CONFIG_FOLDERS)
    folders += cache_and_data_folders()
    return list(dict.fromkeys(Path(os.path.abspath(folder)) for folder in folders))


def gecko_search_folders() -> list[Path]:
    """The folders ``found_profiles`` looks in for Gecko profile roots only, through their
    hidden folders only: the home folder and, on Linux, each Flatpak app's own home
    folder (``FLATPAK_APP_FOLDERS``). ``profile_search_folders`` is searched for them too."""
    folders = [Path.home()]
    if sys.platform not in {"win32", "darwin"}:
        folders += _existing(str(Path.home()), FLATPAK_APP_FOLDERS)
    return folders


# The kinds of profile profile_kind tells apart, in the order it asks for them: a Gecko
# profile root is hidden as a whole, so it is asked first.
PROFILE_KINDS = (
    ("gecko", (GECKO_PROFILE_MARKER,)),
    ("editor", (EDITOR_PROFILE_MARKER,)),
    ("electron", PROFILE_MARKERS),
    ("gecko-single", GECKO_SINGLE_MARKERS),
)


# Each kind's markers as the first name in each and, for a marker below that name, the
# whole marker ("" for a marker that is the name itself).
_KIND_MARKERS = tuple(
    (kind, tuple((marker.partition("/")[0], marker if "/" in marker else "") for marker in markers))
    for kind, markers in PROFILE_KINDS
)

# Whether os.access can leave a link unfollowed here, as os.path.lexists does.
_ACCESS_NO_FOLLOW = os.access in os.supports_follow_symlinks


def _present(path: str) -> bool:
    """Whether ``path`` exists, a broken link too, as ``os.path.lexists`` says, without an
    error raised and caught for each missing name: ``found_profiles`` asks thousands."""
    if _ACCESS_NO_FOLLOW:
        return os.access(path, os.F_OK, follow_symlinks=False)
    return os.path.lexists(path)


def profile_kind(
    folder: str, names: frozenset[str] | None = None, kinds: Iterable[str] | None = None
) -> str | None:
    """ "gecko" when ``folder`` holds ``GECKO_PROFILE_MARKER``, "editor" when it holds
    ``EDITOR_PROFILE_MARKER``, "electron" when it holds one of ``PROFILE_MARKERS``,
    "gecko-single" when it holds one of ``GECKO_SINGLE_MARKERS``, otherwise None.

    ``names``, the names in ``folder`` (``_name_key``) when the caller has listed it
    already, answers for each marker's first name without asking the disk again; each
    first name (``Default`` for ``Default/Cookies`` and ``Default/Network/Cookies``) is
    asked about once. ``kinds`` limits the kinds asked about, when only those count.
    """
    if names is not None and not names:
        # Most folders hold none of the markers' first names.
        return None
    wanted = None if kinds is None else frozenset(kinds)
    prefix = os.path.join(folder, "")
    present: dict[str, bool] = {}
    for kind, markers in _KIND_MARKERS:
        if wanted is not None and kind not in wanted:
            continue
        for first, whole in markers:
            held = present.get(first)
            if held is None:
                held = present[first] = (
                    _name_key(first) in names if names is not None else _present(prefix + first)
                )
            if held and (not whole or _present(prefix + whole)):
                return kind
    return None


def _name_key(name: str) -> str:
    """``name`` as this platform's file system compares it: macOS and Windows ignore case
    by default."""
    return name.casefold() if sys.platform in {"win32", "darwin"} else name


# Each marker's first name, once: what a folder is asked about to tell its kind.
_MARKER_FIRST_NAMES = tuple(
    dict.fromkeys(first for _, markers in _KIND_MARKERS for first, _ in markers)
)

# A folder's stamp: its change time, modification time, inode and device. A folder whose
# stamp is unchanged holds the same names.
_Stamp = tuple[int, int, int, int]

# A folder changed this recently isn't remembered: a name added within the file system's
# timestamp tick after the folder was read would leave its stamp unchanged.
_RECENT_CHANGE_NS = 2_000_000_000


def _folder_stamp(folder: str, follow_symlinks: bool) -> tuple[_Stamp, bool] | None:
    """``folder``'s stamp, with whether what was read in it may be remembered until the
    stamp changes; None when it can't be read. A folder changed in the last
    ``_RECENT_CHANGE_NS`` isn't remembered. The change time is in the stamp because
    restoring a folder's modification time (``os.utime``) can't restore it."""
    try:
        info = os.stat(folder, follow_symlinks=follow_symlinks)
    except OSError:
        return None
    changed = max(info.st_ctime_ns, info.st_mtime_ns)
    stamp = (info.st_ctime_ns, info.st_mtime_ns, info.st_ino, info.st_dev)
    return stamp, time.time_ns() - changed >= _RECENT_CHANGE_NS


@dataclass(frozen=True, slots=True)
class _FolderLook:
    """What ``found_profiles`` read in one folder: its stamp then, which of
    ``_MARKER_FIRST_NAMES`` it held (``_name_key``), and the folders in it when it was
    listed (None when only its markers were asked about)."""

    stamp: _Stamp
    markers: frozenset[str]
    subfolders: tuple[str, ...] | None


# What found_profiles read in each folder of its latest walk, by path, kept while the
# folder's stamp stays the same, so the next walk over unchanged folders costs one stat
# each.
_folder_looks: dict[str, _FolderLook] = {}
_folder_looks_lock = threading.Lock()


def _look_at(
    folder: str, known: dict[str, _FolderLook], list_it: bool
) -> tuple[_FolderLook | None, bool]:
    """What ``folder`` holds, from ``known`` when its stamp is unchanged, with whether it
    may be remembered for the next walk; None when it can't be read.

    With ``list_it`` the folder is listed, for its subfolders (and links to folders) and
    its marker names. Otherwise only each of ``_MARKER_FIRST_NAMES`` is asked about,
    which costs less than listing a folder of many files. A folder changed in the last
    ``_RECENT_CHANGE_NS`` (``_folder_stamp``), or listed with a link in it (whose target
    can change without the folder's stamp), isn't remembered.
    """
    stamped = _folder_stamp(folder, True)
    if stamped is None:
        return None, False
    stamp, settled = stamped
    look = known.get(folder)
    if look is not None and look.stamp == stamp and (look.subfolders is not None or not list_it):
        return look, True
    linked = False
    if list_it:
        subfolders: list[str] = []
        names: set[str] = set()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    names.add(_name_key(entry.name))
                    try:
                        linked = linked or entry.is_symlink()
                        if entry.is_dir():
                            subfolders.append(entry.path)
                    except OSError:
                        continue
        except OSError:
            return None, False
        markers = frozenset(key for key in map(_name_key, _MARKER_FIRST_NAMES) if key in names)
        look = _FolderLook(stamp, markers, tuple(sorted(subfolders)))
    else:
        prefix = os.path.join(folder, "")
        markers = frozenset(
            _name_key(name) for name in _MARKER_FIRST_NAMES if _present(prefix + name)
        )
        look = _FolderLook(stamp, markers, None)
    return look, settled and not linked


@dataclass(frozen=True, slots=True)
class ProfileSearch:
    """Where ``found_profiles`` and ``found_profile`` look: ``folders``
    (``profile_search_folders``) for every kind of profile, and ``gecko_folders``
    (``gecko_search_folders``) for Gecko profile roots in their hidden folders. Read once
    for a batch of files by Rem's file guard, which also resolves each search folder
    once here (``variants``) rather than once per file."""

    folders: tuple[Path, ...]
    gecko_folders: tuple[Path, ...]
    # Each of bases() as given and as resolved, in that order, without repeats.
    variants: tuple[tuple[Path, bool], ...] = field(init=False)
    # Each of bases() and every folder above it: the folders too_broad refuses.
    _holders: frozenset[Path] = field(init=False)

    def __post_init__(self) -> None:
        bases = self.bases()
        variants = dict.fromkeys(
            (variant, gecko_only)
            for base, gecko_only in bases
            for variant in (base, Path(os.path.realpath(base)))
        )
        holders = {folder for base, _ in bases for folder in (base, *base.parents)}
        object.__setattr__(self, "variants", tuple(variants))
        object.__setattr__(self, "_holders", frozenset(holders))

    @classmethod
    def read(cls) -> ProfileSearch:
        return cls(tuple(profile_search_folders()), tuple(gecko_search_folders()))

    def bases(self) -> list[tuple[Path, bool]]:
        """Each search folder, absolute, with whether it is searched for Gecko profile
        roots in its hidden folders only."""
        return [
            *((Path(os.path.abspath(base)), False) for base in self.folders),
            *((Path(os.path.abspath(base)), True) for base in self.gecko_folders),
        ]

    def too_broad(self, folder: Path) -> bool:
        """Whether ``folder`` is a search folder or holds one, such as ``~/.config`` or
        ``~/.var``: a stray profiles.ini there mustn't hide every app's settings."""
        return folder in self._holders


# The kinds of profile that count in the home folder's hidden folders (gecko_only).
GECKO_ONLY_KINDS = ("gecko",)


def _kinds_counted(gecko_only: bool) -> tuple[str, ...] | None:
    """The kinds of profile that count where a folder was found: the home folder's hidden
    folders (``gecko_only``) count Gecko profile roots only, a search folder every kind."""
    return GECKO_ONLY_KINDS if gecko_only else None


# profile_kind's answers for a batch of files, by folder and the kinds asked about.
ProfileKinds = dict[tuple[str, tuple[str, ...] | None], str | None]


def found_profiles(search: ProfileSearch | None = None) -> dict[str, list[str]]:
    """The Gecko, Electron, Chromium and code editor profiles on this computer, found by
    what they hold rather than by name, by ``profile_kind``, keyed by kind.

    Each folder one or two levels down in each of ``profile_search_folders`` is checked:
    two covers scoped names (``~/.config/@org/app``) and folders such as a Flatpak app's
    ``config/<app>``, ``~/.config/mozilla/firefox`` or a tool's Chromium profile in
    ``~/.cache/<tool>/<profile>``. Gecko profile roots are looked for in the hidden folders
    of ``gecko_search_folders`` too, one or two levels down (``~/.librewolf``,
    ``~/.mozilla/firefox``). ``BROWSER_PROFILE_PATHS``, ``ELECTRON_PROFILE_NAMES`` and
    ``EDITOR_PROFILE_NAMES`` stay listed on their own as well, so a profile made after a
    turn starts is still hidden from the next.

    A folder reached from two search folders (``~/.cache`` is one of the home folder's
    hidden folders too) is read once, and what each folder held is remembered for the
    next walk while its stamp stays the same (``_look_at``).
    """
    search = search or ProfileSearch.read()
    found: dict[str, list[str]] = {kind: [] for kind, _ in PROFILE_KINDS}
    with _folder_looks_lock:
        known = dict(_folder_looks)
    seen: dict[str, _FolderLook | None] = {}
    remember: dict[str, _FolderLook] = {}
    answers: dict[str, str | None] = {}

    def look(folder: str, list_it: bool) -> _FolderLook | None:
        if folder in seen:
            had = seen[folder]
            if had is None or had.subfolders is not None or not list_it:
                return had
        folder_look, keep = _look_at(folder, known, list_it)
        seen[folder] = folder_look
        if keep and folder_look is not None:
            remember[folder] = folder_look
        else:
            remember.pop(folder, None)
        return folder_look

    def subfolders(folder: str) -> tuple[str, ...]:
        folder_look = look(folder, True)
        return (
            () if folder_look is None or folder_look.subfolders is None else folder_look.subfolders
        )

    def kind_of(folder: str, gecko_only: bool) -> str | None:
        if folder not in answers:
            if gecko_only and folder not in seen:
                # Only a Gecko profile root counts here, so only its marker is asked about.
                return profile_kind(folder, kinds=GECKO_ONLY_KINDS)
            folder_look = look(folder, False)
            markers = None if folder_look is None else folder_look.markers
            answers[folder] = profile_kind(folder, markers)
        kind = answers[folder]
        counted = _kinds_counted(gecko_only)
        return kind if counted is None or kind in counted else None

    for base, gecko_only in search.bases():
        tops = subfolders(str(base))
        if gecko_only:
            tops = tuple(top for top in tops if os.path.basename(top).startswith("."))
        for top in tops:
            for folder in (top, *subfolders(top)):
                kind = kind_of(folder, gecko_only)
                if kind is None or folder in found[kind]:
                    continue
                if not search.too_broad(Path(folder)):
                    found[kind].append(folder)
    with _folder_looks_lock:
        _folder_looks.clear()
        _folder_looks.update(remember)
    return found


def warm_profile_walk() -> threading.Thread:
    """Walk ``found_profiles`` once on a background thread, so the backend's first turn
    gets a walk over remembered folders (about 10 ms) instead of a fresh one (about 40
    ms on a home folder of some 2,700 app folders). Only this process's memory is
    filled; every later walk still checks each folder's stamp."""

    def walk() -> None:
        try:
            found_profiles()
        except Exception:  # noqa: BLE001 - a turn's own walk runs again and reports
            logger.debug("Warming the profile walk failed", exc_info=True)

    thread = threading.Thread(target=walk, name="profile-walk-warm-up", daemon=True)
    thread.start()
    return thread


def found_profile(
    path: Path, search: ProfileSearch | None = None, kinds: ProfileKinds | None = None
) -> Path | None:
    """The profile ``found_profiles`` lists that holds ``path`` (absolute), or None.

    Asks ``profile_kind`` about only the folders one and two levels down on the way to
    ``path``, in each search folder as given and as resolved, so Rem's file guard can ask
    for every file it lists without walking the app-data folders each time. ``search``
    is read, and its folders resolved, once for a batch of files; without it the folders
    are read for this call. ``kinds`` keeps ``profile_kind``'s answers for a batch of
    files, so files sharing a folder ask the disk about it once; without it each call
    asks again.
    """
    search = search or ProfileSearch.read()
    # A folder holds path when it is one of path's parents, as is_relative_to asks.
    parents = frozenset(path.parents)
    for variant, gecko_only in search.variants:
        if variant not in parents:
            continue
        parts = path.relative_to(variant).parts
        if gecko_only and not parts[0].startswith("."):
            continue
        counted = _kinds_counted(gecko_only)
        for depth in (1, 2):
            if depth > len(parts):
                break
            folder = variant.joinpath(*parts[:depth])
            key = (str(folder), counted)
            if kinds is None:
                kind = profile_kind(key[0], kinds=counted)
            elif key in kinds:
                kind = kinds[key]
            else:
                kind = kinds[key] = profile_kind(key[0], kinds=counted)
            if kind is not None and not search.too_broad(folder):
                return folder
    return None


def _person_folders(names: tuple[str, ...]) -> tuple[str, ...]:
    """``names`` in a profile and in each of its ``CHROMIUM_PERSON_FOLDERS``."""
    folders = ("", *(f"{folder}/" for folder in CHROMIUM_PERSON_FOLDERS))
    return tuple(f"{folder}{name}" for folder in folders for name in names)


# Everything hidden in an Electron or Chromium profile, and in a code editor's.
ELECTRON_SECRET_NAMES = _person_folders((*ELECTRON_PROFILE_SECRETS, *CHROMIUM_PROFILE_SECRETS))
EDITOR_SECRET_NAMES = tuple(dict.fromkeys((*EDITOR_PROFILE_SECRETS, *ELECTRON_SECRET_NAMES)))


def _outermost(paths: list[Path]) -> list[Path]:
    """``paths``, in order, without those inside another of them: a profile found in a
    browser's folder that is hidden as a whole (or in another found profile) adds nothing."""
    listed = set(paths)
    return list(dict.fromkeys(p for p in paths if not any(up in listed for up in p.parents)))


def _profile_secrets(profiles: list[str], names: tuple[str, ...]) -> list[Path]:
    found: list[Path] = []
    for profile in profiles:
        for name in names:
            found += _existing(profile, name)
    return found


def _absolute(value: str) -> Path | None:
    """``value`` as an absolute path, or None when it is empty or relative: the tools
    ignore such a value, so it moves nothing."""
    return Path(os.path.abspath(value)) if value and os.path.isabs(value) else None


def moved_home_folders() -> list[tuple[str, Path]]:
    """The home folders this environment moves: for each of ``XDG_SECRET_VARIABLES`` set
    to an absolute path other than its default, that default (``.config``) and the path."""
    moved: list[tuple[str, Path]] = []
    for name in XDG_SECRET_VARIABLES:
        folder = _absolute(os.environ.get(name, ""))
        default = XDG_DEFAULTS[name]
        if folder is not None and folder != Path(os.path.abspath(Path.home() / default)):
            moved.append((default, folder))
    return moved


def moved_places(entries: tuple[str, ...]) -> list[tuple[Path, str]]:
    """Where ``entries`` ("~/.config/gh") in a moved home folder are too: each as the
    folder its XDG variable names and the rest of the entry ("gh"), which may hold "*"."""
    found: list[tuple[Path, str]] = []
    for default, folder in moved_home_folders():
        for entry in entries:
            relative = PurePosixPath(entry.removeprefix("~/"))
            if relative.is_relative_to(default):
                found.append((folder, str(relative.relative_to(default))))
    return found


def tool_secret_paths() -> list[Path]:
    """The credential folders and files the tools' own variables name
    (``TOOL_SECRET_FOLDERS``, ``TOOL_SECRET_FILES``), absolute, whether or not they exist.

    A folder variable naming the root or a folder above the home folder is skipped:
    hiding it would hide every file a turn works on.
    """
    home = Path(os.path.abspath(Path.home()))
    found: list[Path] = []
    for name, inside in TOOL_SECRET_FOLDERS.items():
        folder = _absolute(os.environ.get(name, ""))
        if folder is not None and (inside or not home.is_relative_to(folder)):
            found.append(folder / inside if inside else folder)
    for name in TOOL_SECRET_FILES:
        value = os.environ.get(name, "")
        for item in value.split(os.pathsep) if name in LIST_VARIABLES else [value]:
            path = _absolute(item)
            if path is not None:
                found.append(path)
    return found


def relocated_secret_paths() -> list[Path]:
    """The credential stores outside their home folder places, absolute, as given and as
    resolved, whether or not they exist (an entry with "*" as the files it matches that
    do): ``HOME_SECRET_PATHS`` where the XDG variables move them (``moved_places``) and
    what the tools' own variables name
    (``tool_secret_paths``)."""
    moved = [
        path
        for folder, place in moved_places(HOME_SECRET_PATHS)
        for path in (_existing(str(folder), place) if "*" in place else [folder / place])
    ]
    return _with_resolved([*moved, *tool_secret_paths()])


def browser_profile_paths(
    electron_profile: str | None = None, *, discovered: dict[str, list[str]] | None = None
) -> list[Path]:
    """Browser profile folders and files on this computer, absolute, as given and as resolved.

    The user's browsers' profiles (``BROWSER_PROFILE_PATHS``) and every other Gecko
    browser's or mail app's profile root as a whole, the sign-ins
    (``ELECTRON_SECRET_NAMES``) in the desktop app's Electron profiles
    (``electron_profiles``) and in every other Electron or Chromium app's profile, and
    the sign-ins (``GECKO_SINGLE_SECRETS``) in each single Gecko profile, each found by
    ``found_profiles`` (or ``discovered``, its answer read once). Only paths that exist
    are listed, so Codex's profile and bubblewrap can hide each one.
    """
    found: list[Path] = []
    home = str(Path.home())
    for pattern in BROWSER_PROFILE_PATHS:
        found += _existing(home, pattern.removeprefix("~/"))
    for folder, pattern in moved_places(BROWSER_PROFILE_PATHS):
        found += _existing(str(folder), pattern)
    discovered = discovered if discovered is not None else found_profiles()
    found += [Path(folder) for folder in discovered["gecko"]]
    profiles = [*electron_profiles(electron_profile), *discovered["electron"]]
    found += _profile_secrets(list(dict.fromkeys(profiles)), ELECTRON_SECRET_NAMES)
    found += _profile_secrets(discovered["gecko-single"], GECKO_SINGLE_SECRETS)
    return _outermost([path for path in _with_resolved(found) if os.path.lexists(path)])


def editor_profile_paths(*, discovered: dict[str, list[str]] | None = None) -> list[Path]:
    """The sign-ins in the code editors' profiles on this computer, absolute, as given and
    as resolved: ``EDITOR_SECRET_NAMES`` in each of ``editor_profiles`` and in every other
    VS Code-family editor's profile (``found_profiles``, or ``discovered``). Only paths
    that exist are listed, as for ``browser_profile_paths``."""
    discovered = discovered if discovered is not None else found_profiles()
    profiles = [*editor_profiles(), *discovered["editor"]]
    found = _profile_secrets(list(dict.fromkeys(profiles)), EDITOR_SECRET_NAMES)
    return _outermost([path for path in _with_resolved(found) if os.path.lexists(path)])


def secret_paths() -> list[str]:
    """Everything a sandboxed turn's commands and file tools can't read in the home folder.

    The credential stores and apps' sign-ins (``HOME_SECRET_PATHS``, an entry with "*" as
    the files it matches) and where the environment moves them
    (``relocated_secret_paths``), the browser profiles and the code editors' sign-ins on
    this computer (``browser_profile_paths``, ``editor_profile_paths``). Claude Code's
    sandbox and deny rules, Codex's permission profile, the bubblewrap masks and the MCP
    server box all hide this list, and Rem's file guard covers every place in it
    (``secret_places``, ``relocated_secret_paths``, ``moved_places``).
    """
    discovered = found_profiles()
    home = str(Path.home())
    matched = [
        path
        for entry in HOME_SECRET_PATHS
        if "*" in entry
        for path in _existing(home, entry.removeprefix("~/"))
    ]
    found = [
        *_with_resolved(matched),
        *relocated_secret_paths(),
        *browser_profile_paths(discovered=discovered),
        *editor_profile_paths(discovered=discovered),
    ]
    stores = [path for path in HOME_SECRET_PATHS if "*" not in path]
    listed = {os.path.expanduser(path) for path in stores}
    absolute = (str(path) for path in found if str(path) not in listed)
    return [*stores, *dict.fromkeys(absolute)]


def secret_places() -> tuple[str, ...]:
    """The places in the home folder, relative to it, that hold everything
    ``secret_paths`` can name there on any platform, for Rem's file guard
    (``rem_home.SENSITIVE_HOME``): the stores, the browser profiles (a "*" in a name
    stands for any text) and the whole of each code editor's and the desktop app's default
    profile folder."""
    places = [path.removeprefix("~/") for path in (*HOME_SECRET_PATHS, *BROWSER_PROFILE_PATHS)]
    places += [
        f"{folder}/{name}"
        for folder in HOME_APP_DATA_FOLDERS
        for name in (*EDITOR_PROFILE_NAMES, *ELECTRON_PROFILE_NAMES)
    ]
    return tuple(dict.fromkeys(places))


def profile_folders() -> list[Path]:
    """The desktop app's and the code editors' profile folders, wherever this computer
    keeps them (``XDG_CONFIG_HOME``, ``APPDATA``, the folder Electron named), absolute.

    Not resolved: Rem's file guard asks for each file it lists, and ``secret_places``
    already covers the default folders under the resolved home folder. The guard finds
    every other profile ``found_profiles`` lists with ``found_profile``."""
    return [Path(folder) for folder in (*electron_profiles(), *editor_profiles())]


def in_place(path: Path, base: Path, place: str) -> bool:
    """Whether ``path`` is the place ``place`` names in ``base``, or inside it.

    A "*" in ``place`` stands for any text within one name, as in ``secret_places``;
    ``base`` and ``path`` are taken as written.
    """
    if not path.is_relative_to(base):
        return False
    parts = path.relative_to(base).parts
    wanted = PurePosixPath(place).parts
    return len(parts) >= len(wanted) and all(
        fnmatch.fnmatchcase(part, name) for part, name in zip(parts, wanted, strict=False)
    )


# Folders in Raticode's data folder that hold keys or grants; data_credential_names()
# adds every provider's account folders. "computer-grants" is
# gofer.ui.computer_tools.GRANTS_FOLDER.
PROVIDER_CONFIGS_FOLDER = "provider-configs"
DATA_CREDENTIAL_FOLDERS = (
    "devices",
    "browser-grants",
    "computer-grants",
    PROVIDER_CONFIGS_FOLDER,
)


def data_credential_names(data_dir: Path) -> list[str]:
    """Credential folders in the data folder, as names, whether or not they exist yet.

    Raticode's own data folder holds paired-device keys, site grants and every
    provider's account folders.
    """
    from gofer.core.provider_accounts import account_folder_names, hidden_account_folders

    names = [*DATA_CREDENTIAL_FOLDERS]
    for name in account_folder_names():
        if name not in names:
            names.append(name)
    for folder in hidden_account_folders(data_dir):
        if folder.parent == data_dir and folder.name not in names:
            names.append(folder.name)
    return names


def secrets_folders() -> list[Path]:
    """A headless backend's read-only secrets folder and systemd's credentials folder.

    The configured folder (``--secrets-dir``, or ``$CREDENTIALS_DIRECTORY`` by default)
    holds the Jev key and other keychain secrets, such as workflow secrets. systemd's
    folder is listed too in case it differs, from the sealed copy once startup moved it
    out of the environment. Each folder is listed as given and as
    resolved, so a symlinked path can't be read under its other name.
    """
    from gofer.core.secrets_folder import CREDENTIALS_DIRECTORY_ENV, configured_secrets_dir
    from gofer.utils.process import credential_env

    candidates: list[Path] = []
    configured = configured_secrets_dir()
    if configured is not None:
        candidates.append(configured)
    systemd = credential_env(CREDENTIALS_DIRECTORY_ENV).strip()
    if systemd:
        candidates.append(Path(systemd))
    return _with_resolved(candidates)


def _with_resolved(paths: list[Path]) -> list[Path]:
    found: dict[Path, None] = {}
    for path in paths:
        path = Path(os.path.abspath(path.expanduser()))
        found.setdefault(path)
        found.setdefault(path.resolve())
    return list(found)


def data_secret_files(data_dir: Path | None = None) -> list[Path]:
    """Key files in the data folder that sit beside files a turn still reads, existing ones.

    A headless backend's owner token (full API access) is next to the ``endpoint.json``
    the CLI in a turn reads to find the backend, so the file is hidden, not its folder.
    Raticode's default data folder is always covered, as well as ``data_dir``.
    """
    found: list[Path] = []
    for root in (data_dir, get_data_dir()):
        if root is None:
            continue
        path = Path(os.path.abspath(root.expanduser())) / "headless" / "owner-token"
        if path not in found and os.path.lexists(path):
            found.append(path)
    return found


def credential_folders(data_dir: Path | None = None) -> list[Path]:
    """Every credential folder Raticode creates, absolute, as given and as resolved.

    Includes account folders that don't exist yet, so a turn can't create one ahead of
    the user and leave a settings file in it. Raticode's default data folder is always
    covered, as well as ``data_dir`` when a caller runs with another one.
    """
    roots: list[Path] = []
    for root in (data_dir, get_data_dir()):
        if root is not None:
            root = Path(os.path.abspath(root.expanduser()))
            if root not in roots:
                roots.append(root)
    folders: list[Path] = []
    for root in roots:
        folders += [root / name for name in data_credential_names(root)]
    return _with_resolved([*folders, *secrets_folders()])


def inside_credential_folder(path: Path, data_dir: Path | None = None) -> Path | None:
    """The credential folder ``path`` is in (or is, or holds), or None."""
    target = Path(os.path.abspath(path.expanduser()))
    resolved = target.resolve()
    for folder in credential_folders(data_dir):
        for candidate in (target, resolved):
            if candidate.is_relative_to(folder) or folder.is_relative_to(candidate):
                return folder
    return None


# The last part of a .env file's name that makes it a template with no real values:
# .env.example, .env.local.sample, 1Password's .env.tpl and the like.
ENV_TEMPLATE_ENDINGS = "example|sample|template|tpl|tmpl|dist|defaults?"
# .env and every variant (.env.production.local), but not a template (ENV_TEMPLATE_ENDINGS).
ENV_FILE_NAME = rf"^\.env(?!(?:\.[^.]+)*\.(?:{ENV_TEMPLATE_ENDINGS})$)(?:\.[^.]+)*$"

# Key and credential material by exact name or container type: key and certificate
# containers, Developer ID files, SSH keys, .env files (not templates: ENV_FILE_NAME)
# and tools' sign-in files. A .pem, .csr or .key file whose contents show no key
# (public_by_contents) isn't one. Rem's file guard holds these
# back and locks a phone that asks for one (gofer.ui.rem_home.secret_file), and
# sandboxed turns can't read them in the user's other projects
# (other_project_key_files). Narrower than rem_home's SECRET_NAME on purpose:
# "tokens.py" or "credential-security-audit.html" are held back from Rem's replies like
# any secret-looking name, but they aren't keys, and a phone asking for them isn't
# locked. frontend/electron/secret-files.cjs keeps a copy for Rem's browser uploads.
KEY_MATERIAL_NAME = re.compile(
    r"\.(key|p12|pfx|pem|p8|csr|jks|keystore|kdbx|ppk|mobileprovision|provisionprofile"
    r"|keychain(-db)?)$"
    r"|^devid([._-]|$)|^id_(rsa|dsa|ecdsa|ed25519)(_sk)?$"
    rf"|{ENV_FILE_NAME}"
    r"|^auth\.json$|^\.credentials\.json$|^[._]netrc$|^\.pgpass$|^\.git-credentials$"
    # Other tools' secret and sign-in files that live in projects.
    r"|^\.envrc$|^\.dev\.vars$|^secrets\.toml$|^\.npmrc$|^\.pypirc$"
    r"|\.tfvars$|\.tfstate(\.backup)?$|^client_secret[^/]*\.json$|^service[-_]?account[^/]*\.json$"
    # The AWS root account's key download and OpenVPN profiles, which hold their keys.
    r"|^rootkey\.csv$|\.ovpn$",
    re.IGNORECASE,
)

# Folders the walk for key files never looks in: version control, installed packages,
# virtual environments, caches and build output.
KEY_FILE_SKIPPED_FOLDERS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".cache",
        ".uv-cache",
        ".gradle",
        ".next",
        "build",
        "dist",
        "target",
    }
)
# Folders the walk looks at for one turn, as many as the nested-git walk takes
# (claude_sandbox._NESTED_REPOSITORY_FOLDER_LIMIT). Past it the walk stops and logs it;
# key files in the folders it didn't reach stay readable.
KEY_FILE_FOLDER_LIMIT = 20_000


@dataclass(frozen=True, slots=True)
class _FolderListing:
    """What one folder held when it was last listed: its key files (with whether each
    is a link), the folders to look in below it and, when the listing looked for them,
    the files whose contents may make them key files (``KEY_CONTENT_SUFFIXES``), or
    None when it didn't."""

    stamp: _Stamp
    files: tuple[tuple[str, bool], ...]
    folders: tuple[str, ...]
    by_contents: tuple[str, ...] | None = None


# Each folder's last listing, by path. A folder whose stamp (``_folder_stamp``) is
# unchanged holds the same names, so it isn't listed again.
_listings: dict[str, _FolderListing] = {}
_listings_lock = threading.Lock()
# The walks that stopped at the folder limit, logged once each.
_limits_logged: set[tuple[str, ...]] = set()


def _listing(folder: str, *, by_contents: bool = False) -> _FolderListing | None:
    """``folder``'s listing, from the cache when the folder hasn't changed since. A
    folder ``_folder_stamp`` says not to remember, one changed too recently to trust its
    stamp, is listed again on every walk.

    With ``by_contents`` the listing also names the regular files, not links, that
    ``key_file_contents`` may find to be key files by what they hold.
    """
    stamped = _folder_stamp(folder, False)
    if stamped is None:
        return None
    stamp, settled = stamped
    with _listings_lock:
        cached = _listings.get(folder)
    if (
        cached is not None
        and cached.stamp == stamp
        and (not by_contents or cached.by_contents is not None)
    ):
        return cached
    files: list[tuple[str, bool]] = []
    folders: list[str] = []
    candidates: list[str] = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in KEY_FILE_SKIPPED_FOLDERS:
                            folders.append(entry.name)
                    elif KEY_MATERIAL_NAME.search(entry.name):
                        if entry.is_file():
                            files.append((entry.name, entry.is_symlink()))
                    elif (
                        by_contents
                        and entry.name.lower().endswith(KEY_CONTENT_SUFFIXES)
                        and entry.is_file(follow_symlinks=False)
                    ):
                        candidates.append(entry.name)
                except OSError:
                    continue
    except OSError:
        return None
    listing = _FolderListing(
        stamp,
        tuple(sorted(files)),
        tuple(sorted(folders)),
        tuple(sorted(candidates)) if by_contents else None,
    )
    with _listings_lock:
        if settled:
            _listings[folder] = listing
        else:
            _listings.pop(folder, None)
    return listing


# Downloaded keys whose names say nothing, found by what they hold in the personal
# folders only (project folders are walked by name alone, to keep the walk cheap): the
# AWS console's access key CSV, which `aws configure import` reads, and a Google
# service-account key saved under its generated name (my-proj-1a2b3c4d5e6f.json).
KEY_CONTENT_SUFFIXES = (".csv", ".json")
# Larger files are never opened; of the rest only the start is read.
KEY_CONTENT_SIZE_LIMIT = 64 * 1024
_KEY_CONTENT_READ = 4 * 1024
_AWS_KEY_COLUMNS = frozenset({"access key id", "secret access key"})
_SERVICE_ACCOUNT_TYPE = re.compile(r'"type"\s*:\s*"service_account"')
# A file's stamp: its inode, size, modification time, device and change time. The change
# time is in it because restoring a file's modification time (``os.utime``) after
# rewriting it in place can't restore that.
_FileStamp = tuple[int, int, int, int, int]


def _file_stamp(info: os.stat_result) -> _FileStamp:
    return (info.st_ino, info.st_size, info.st_mtime_ns, info.st_dev, info.st_ctime_ns)


# Each file's last answer, by path, with the stamp it was read at: an unchanged file
# isn't read again.
_contents: dict[str, tuple[_FileStamp, bool]] = {}


def _open_regular(path: str, info: os.stat_result, size_limit: int | None) -> int | None:
    """A read-only descriptor for the regular file ``path``, or None when it can't be
    opened, is larger than ``size_limit`` (None for any size) or is no longer the file
    ``info`` describes. Links aren't followed, and a FIFO swapped in doesn't block."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    except OSError:
        return None
    try:
        opened = os.fstat(fd)
    except OSError:
        opened = None
    if (
        opened is None
        or not stat.S_ISREG(opened.st_mode)
        or (opened.st_ino, opened.st_dev) != (info.st_ino, info.st_dev)
        or (size_limit is not None and opened.st_size > size_limit)
    ):
        os.close(fd)
        return None
    return fd


def _read_fd(fd: int, read: int) -> bytes:
    """Up to ``read`` bytes from ``fd``'s current position."""
    head = b""
    while len(head) < read:
        chunk = os.read(fd, read - len(head))
        if not chunk:
            break
        head += chunk
    return head


def _read_head(
    path: str,
    info: os.stat_result,
    *,
    size_limit: int | None = KEY_CONTENT_SIZE_LIMIT,
    read: int = _KEY_CONTENT_READ,
) -> bytes | None:
    """The first ``read`` bytes of the regular file ``path``, or None when
    ``_open_regular`` can't open it or it can't be read."""
    fd = _open_regular(path, info, size_limit)
    if fd is None:
        return None
    try:
        return _read_fd(fd, read)
    except OSError:
        return None
    finally:
        os.close(fd)


def _holds_key(name: str, head: bytes) -> bool:
    """Whether a file's start shows a key: a CSV whose header row has both AWS key
    columns, or a Google service-account JSON with its private key."""
    text = head.decode("utf-8", errors="replace").lstrip("﻿")
    if name.lower().endswith(".csv"):
        header = text.splitlines()[0] if text else ""
        cells = {cell.strip().strip('"').strip().lower() for cell in header.split(",")}
        return _AWS_KEY_COLUMNS <= cells
    return bool(_SERVICE_ACCOUNT_TYPE.search(text)) and '"private_key"' in text


def key_file_contents(path: str | Path) -> bool:
    """Whether ``path``, a regular file and not a link, ending in ``.csv`` or ``.json``
    and at most ``KEY_CONTENT_SIZE_LIMIT`` bytes, holds an AWS access key or a Google
    service-account key (``_holds_key``). The answer is kept until the file's inode,
    size, modification time, device or change time (``_file_stamp``) changes, so a file
    rewritten in place with its modification time put back is read again. A file that
    can't be opened isn't one."""
    name = os.fspath(path)
    if not name.lower().endswith(KEY_CONTENT_SUFFIXES):
        return False
    try:
        info = os.stat(name, follow_symlinks=False)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_size > KEY_CONTENT_SIZE_LIMIT:
        return False
    stamp = _file_stamp(info)
    with _listings_lock:
        cached = _contents.get(name)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    head = _read_head(name, info)
    if head is None:
        return False
    answer = _holds_key(name, head)
    with _listings_lock:
        _contents[name] = (stamp, answer)
    return answer


def downloaded_key_file(path: Path) -> bool:
    """Whether ``path`` is in the home folder's personal folders (``personal_folders``)
    and holds a key by its contents (``key_file_contents``), as the key-file walk
    finds there. Rem's file guard locks a phone that asks for one
    (``gofer.ui.rem_home.secret_file``)."""
    if not path.name.lower().endswith(KEY_CONTENT_SUFFIXES):
        return False
    resolved = Path(os.path.realpath(path))
    if not any(resolved.is_relative_to(folder) for folder in personal_folders()):
        return False
    return key_file_contents(resolved)


# Endings KEY_MATERIAL_NAME matches that also name public files, told apart by what they
# hold (public_by_contents): PEM text (.pem, .csr) of certificates, certificate requests,
# revocation lists, public keys or parameters only, and a Keynote document saved as one
# file (.key), which is a ZIP archive (_keynote_document).
PUBLIC_PEM_SUFFIXES = (".pem", ".csr")
KEYNOTE_SUFFIX = ".key"
# The PEM block labels that hold no secret. Any other label, or "PRIVATE KEY" anywhere
# in the file, keeps it hidden.
PUBLIC_PEM_LABELS = frozenset(
    {
        "CERTIFICATE",
        "TRUSTED CERTIFICATE",
        "X509 CRL",
        "CERTIFICATE REQUEST",
        "NEW CERTIFICATE REQUEST",
        "PUBLIC KEY",
        "RSA PUBLIC KEY",
        "DH PARAMETERS",
        "EC PARAMETERS",
    }
)
# A PEM file is read whole, up to this size; a bigger one stays hidden. Mozilla's
# certificate bundle (certifi's cacert.pem) is about 230 KB.
PUBLIC_PEM_SIZE_LIMIT = 1024 * 1024
_PEM_BEGIN = re.compile(rb"-----BEGIN ([^-\r\n]{1,64})-----")
_ZIP_MAGIC = b"PK\x03\x04"
# A .key file larger than this stays hidden: a Keynote deck is read whole, and each of
# its entries unpacked, before it counts as public.
KEYNOTE_SIZE_LIMIT = 64 * 1024 * 1024
# A deck with more entries than this, or whose entries unpack to more bytes than this,
# stays hidden.
_KEYNOTE_ENTRY_LIMIT = 20_000
_KEYNOTE_UNPACKED_LIMIT = 256 * 1024 * 1024
# Text that starts a private key: a PEM block (OpenSSL, OpenSSH) or a PuTTY key file.
_KEY_MARKERS = (b"-----BEGIN", b"PuTTY-User-Key-File")
_KEY_MARKER_OVERLAP = max(len(marker) for marker in _KEY_MARKERS) - 1
_SCAN_CHUNK = 1024 * 1024
# Each file's last public_by_contents answer, by path, as in _contents.
_public_answers: dict[str, tuple[_FileStamp, bool]] = {}


def _public_pem(text: bytes) -> bool:
    """Whether PEM text holds blocks, all of them public (``PUBLIC_PEM_LABELS``), and no
    private key anywhere."""
    if b"PRIVATE KEY" in text:
        return False
    labels = _PEM_BEGIN.findall(text)
    return bool(labels) and all(
        label.decode("ascii", "replace") in PUBLIC_PEM_LABELS for label in labels
    )


def _holds_key_marker(stream: IO[bytes], budget: int) -> int | None:
    """Read ``stream`` to its end in chunks and return how much of ``budget`` is left, or
    None when it holds a ``_KEY_MARKERS`` string or runs past ``budget`` bytes."""
    tail = b""
    while True:
        chunk = stream.read(_SCAN_CHUNK)
        if not chunk:
            return budget
        budget -= len(chunk)
        window = tail + chunk
        if budget < 0 or any(marker in window for marker in _KEY_MARKERS):
            return None
        tail = window[-_KEY_MARKER_OVERLAP:]


def _keynote_document(path: str, info: os.stat_result) -> bool:
    """Whether the regular file ``path`` is a Keynote document: a ZIP archive of at most
    ``KEYNOTE_SIZE_LIMIT`` bytes that holds no private key anywhere. The file's bytes are
    searched whole for ``_KEY_MARKERS`` (a key stored in an entry or between entries), and
    so is every entry once unpacked (a key compressed in an entry, under any name). An
    archive with no entries or an encrypted one, one that unpacks past
    ``_KEYNOTE_UNPACKED_LIMIT`` bytes or can't be read, and a PEM key behind a ZIP
    signature, aren't Keynote documents."""
    fd = _open_regular(path, info, KEYNOTE_SIZE_LIMIT)
    if fd is None:
        return False
    try:
        with os.fdopen(fd, "rb") as file:
            if file.read(len(_ZIP_MAGIC)) != _ZIP_MAGIC:
                return False
            file.seek(0)
            if _holds_key_marker(file, KEYNOTE_SIZE_LIMIT) is None:
                return False
            file.seek(0)
            if not zipfile.is_zipfile(file):
                return False
            with zipfile.ZipFile(file) as archive:
                entries = archive.infolist()
                if not entries or len(entries) > _KEYNOTE_ENTRY_LIMIT:
                    return False
                budget = _KEYNOTE_UNPACKED_LIMIT
                for entry in entries:
                    if entry.flag_bits & 0x1:
                        return False
                    with archive.open(entry) as member:
                        left = _holds_key_marker(member, budget)
                    if left is None:
                        return False
                    budget = left
                return True
    except (OSError, ValueError, RuntimeError, NotImplementedError, EOFError, zipfile.BadZipFile):
        return False
    except Exception:  # noqa: BLE001 - a malformed archive (zlib, lzma) is never public
        return False


def public_by_contents(path: str | Path, name_rule: re.Pattern[str] | None = None) -> bool:
    """Whether ``path``, named like key material only by its ending (.pem, .csr or .key),
    holds no key: a regular file, not a link, of public PEM blocks only (``_public_pem``,
    read whole up to ``PUBLIC_PEM_SIZE_LIMIT``), or a .key file that is a real ZIP
    archive with no private key in its bytes or its unpacked entries (a Keynote document,
    ``_keynote_document``).

    A name whose part before the ending matches ``name_rule`` (``KEY_MATERIAL_NAME`` by
    default) is never public: ``devid.pem`` or ``id_rsa.pem`` stay hidden whatever they
    hold. The answer is kept until the file's stamp (``_file_stamp``) changes, its
    change time included, so a file rewritten in place with its modification time put
    back is read again; a file that can't be read isn't public.
    """
    name = os.fspath(path)
    stem, suffix = os.path.splitext(os.path.basename(name))
    suffix = suffix.lower()
    if suffix not in (*PUBLIC_PEM_SUFFIXES, KEYNOTE_SUFFIX):
        return False
    if (name_rule or KEY_MATERIAL_NAME).search(stem):
        return False
    try:
        info = os.stat(name, follow_symlinks=False)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    stamp = _file_stamp(info)
    with _listings_lock:
        cached = _public_answers.get(name)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    if suffix == KEYNOTE_SUFFIX:
        answer = _keynote_document(name, info)
    else:
        limit = PUBLIC_PEM_SIZE_LIMIT
        head = _read_head(name, info, size_limit=limit, read=limit + 1)
        # A file that grew past the limit while it was read isn't known to be public.
        answer = head is not None and len(head) <= limit and _public_pem(head)
    with _listings_lock:
        _public_answers[name] = (stamp, answer)
    return answer


# The home folder's personal folders, where downloaded or saved keys end up.
PERSONAL_FOLDER_NAMES = ("Documents", "Downloads", "Desktop")
# Their entries in ~/.config/user-dirs.dirs, which moves or renames them on Linux.
_USER_DIRS_ENTRY = re.compile(
    r'^\s*XDG_(?:DOCUMENTS|DOWNLOAD|DESKTOP)_DIR\s*=\s*"([^"]*)"\s*$', re.MULTILINE
)
# user-dirs.dirs is a few lines long; a bigger one isn't read past this.
_USER_DIRS_LIMIT = 64 * 1024


def _user_dirs_folders(home: Path) -> list[Path]:
    """The Documents, Downloads and Desktop folders ``user-dirs.dirs`` names, as
    written (``$HOME/`` expanded to ``home``).

    Read from ``$XDG_CONFIG_HOME`` and ``~/.config`` both, as ``electron_app_data``
    does: the backend's own environment can name another config folder than the
    desktop session the folders were set in.
    """
    config_dirs = [home / ".config"]
    configured = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if os.path.isabs(configured) and Path(configured) != config_dirs[0]:
        config_dirs.insert(0, Path(configured))
    folders: list[Path] = []
    for config_dir in config_dirs:
        try:
            with open(config_dir / "user-dirs.dirs", encoding="utf-8", errors="replace") as file:
                text = file.read(_USER_DIRS_LIMIT)
        except OSError:
            continue
        for value in _USER_DIRS_ENTRY.findall(text):
            if value == "$HOME" or value.startswith("$HOME/"):
                value = str(home) + value[len("$HOME") :]
            if os.path.isabs(value):
                folders.append(Path(os.path.normpath(value)))
    return folders


def personal_folders() -> list[Path]:
    """The home folder's Documents, Downloads and Desktop folders, resolved: by those
    names, and on Linux where ``user-dirs.dirs`` puts them when that is inside the home
    folder. A folder that is missing, or is the home folder or holds it (user-dirs
    points a turned-off folder at ``$HOME``), is left out, so the whole home folder is
    never walked.
    """
    home = Path(os.path.abspath(Path.home()))
    real_home = Path(os.path.realpath(home))
    named = [home / name for name in PERSONAL_FOLDER_NAMES]
    if sys.platform.startswith("linux"):
        named += [
            folder
            for folder in _user_dirs_folders(home)
            if any(folder != h and folder.is_relative_to(h) for h in (home, real_home))
        ]
    folders: list[Path] = []
    for folder in named:
        path = Path(os.path.realpath(folder))
        if path.is_dir() and not real_home.is_relative_to(path):
            folders.append(path)
    return list(dict.fromkeys(folders))


def key_file_places(roots: Iterable[Path], personal: Iterable[Path] | None = None) -> list[Path]:
    """The folders ``other_project_key_files`` walks: each project folder, then the
    folder each one sits in, which holds the projects beside it (``~/Projects``), then
    the home folder's personal folders (``personal``, by default ``personal_folders``).
    The projects come first so a large Downloads folder can't use up the walk's folder
    limit before them.

    A project directly in the home folder or the root folder has no such folder: the
    whole home folder isn't walked.
    """
    home = Path(os.path.realpath(Path.home()))
    projects: list[Path] = []
    beside: list[Path] = []
    for root in roots:
        path = Path(os.path.realpath(root))
        if not path.is_dir():
            continue
        projects.append(path)
        parent = path.parent
        if parent != path and not home.is_relative_to(parent):
            beside.append(parent)
    if personal is None:
        personal = personal_folders()
    return list(dict.fromkeys([*projects, *beside, *personal]))


def other_project_key_files(
    roots: Iterable[Path],
    own: Iterable[Path],
    *,
    limit: int = KEY_FILE_FOLDER_LIMIT,
) -> list[Path]:
    """The key files in the user's projects that a sandboxed turn can't read.

    Every file whose name ``KEY_MATERIAL_NAME`` matches, apart from public certificates
    and Keynote documents (``public_by_contents``), in ``roots`` (Rem's project
    folders), the folders beside them and the home folder's Documents, Downloads and
    Desktop folders (``key_file_places``), apart from those in
    ``own`` folders: the turn's own project, worktree and scratch folder. In the
    personal folders, a CSV or JSON file whose contents hold a key
    (``key_file_contents``) is listed too. Folders in
    ``KEY_FILE_SKIPPED_FOLDERS`` and links to folders aren't looked in. A key file that
    is a link is listed with the file it leads to. Paths are resolved. Each folder's
    listing is kept until the folder changes (``_listing``), and each file's contents
    answer until the file changes, so a turn mostly checks each folder's time. Past
    ``limit`` folders the walk stops and logs that it did.
    """
    personal = personal_folders()
    places = key_file_places(roots, personal)
    by_contents = set(personal)
    owned = list(dict.fromkeys(Path(os.path.realpath(folder)) for folder in own))
    found: dict[Path, None] = {}
    seen: set[str] = set()
    looked = 0
    for place in places:
        contents = place in by_contents
        pending = [str(place)]
        while pending:
            folder = pending.pop()
            if folder in seen or any(Path(folder).is_relative_to(o) for o in owned):
                continue
            seen.add(folder)
            looked += 1
            if looked > limit:
                _log_limit(places, limit)
                return list(found)
            listing = _listing(folder, by_contents=contents)
            if listing is None:
                continue
            for name, link in listing.files:
                path = Path(folder, name)
                # Asked each walk, not kept in the listing: a file can change without
                # its folder changing.
                if public_by_contents(path):
                    continue
                found[path] = None
                if link:
                    target = Path(os.path.realpath(path))
                    if not any(target.is_relative_to(o) for o in owned):
                        found[target] = None
            if contents:
                for name in listing.by_contents or ():
                    path = Path(folder, name)
                    if key_file_contents(path):
                        found[path] = None
            pending += [os.path.join(folder, name) for name in reversed(listing.folders)]
    return list(found)


def _log_limit(places: list[Path], limit: int) -> None:
    key = tuple(str(place) for place in places)
    with _listings_lock:
        if key in _limits_logged:
            return
        _limits_logged.add(key)
    logger.warning(
        "Looked through %d folders in %s for key files outside the turn's own folders and "
        "stopped: key files in the rest stay readable to sandboxed turns.",
        limit,
        ", ".join(key),
    )
