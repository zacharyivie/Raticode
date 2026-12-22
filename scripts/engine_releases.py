"""Fail when GeckoView or Electron misses a security release that shipped over a day ago.

The phone's browser engine is GeckoView, pinned in ``mobile/android/gradle/libs.versions.toml``;
the desktop's is Electron, locked in ``frontend/package-lock.json``. Advisory databases list
engine fixes late or not at all, so this check reads the release feeds directly:

- GeckoView: Mozilla's Maven metadata lists every release build. A build ships as the
  first Firefox release of its major on or after the day it was built, and Mozilla's
  product-details feed says when that release shipped.
- Electron: the npm registry lists the newer releases of the locked major and when each
  was published. A release whose GitHub release notes name a CVE, backport fixes from
  upstream (Chromium, V8 and the rest) or move to a newer Chromium is a security release.
  Electron's notes list those backports by project, never by CVE.

A newer release that shipped more than a day ago fails the check, naming both versions.
A feed that can't be read or parsed fails it too, so a network fault can't pass as current.
The comparisons below are pure functions; only ``fetch`` touches the network.

Run it alone with ``python scripts/engine_releases.py``; ``scripts/audit-dependencies.py``
runs it as part of the dependency audit.
"""

from __future__ import annotations

import http.client
import json
import re
import sys
import tomllib
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
GECKOVIEW_PIN_FILE = "mobile/android/gradle/libs.versions.toml"
ELECTRON_LOCK_FILE = "frontend/package-lock.json"
GECKOVIEW_METADATA = (
    "https://maven.mozilla.org/maven2/org/mozilla/geckoview/geckoview/maven-metadata.xml"
)
FIREFOX_RELEASES = "https://product-details.mozilla.org/1.0/firefox.json"
ELECTRON_PACKAGE = "https://registry.npmjs.org/electron"
ELECTRON_RELEASE_NOTES = "https://api.github.com/repos/electron/electron/releases/tags/v{version}"
# A release may ship late in the day; give the pin one full day to catch up.
GRACE = timedelta(days=1)
TIMEOUT_SECONDS = 60

Fetch = Callable[[str], str]


class FeedError(Exception):
    """A release feed couldn't be read or didn't have the expected shape."""


class Overdue(NamedTuple):
    engine: str
    pinned: str
    newer: str
    shipped: date
    detail: str

    def message(self, today: date) -> str:
        days = (today - self.shipped).days
        return (
            f"{self.engine} {self.pinned} is behind {self.newer}, which shipped on "
            f"{self.shipped.isoformat()} ({days} days ago){self.detail}."
        )


# --- pins ---------------------------------------------------------------------------


def geckoview_pin(versions_toml: str) -> str:
    version = tomllib.loads(versions_toml)["versions"]["geckoview"]
    if not isinstance(version, str):
        raise ValueError("geckoview version is not a string")
    geckoview_build(version)
    return version


def electron_locked(package_lock: str) -> str:
    version = json.loads(package_lock)["packages"]["node_modules/electron"]["version"]
    if not isinstance(version, str):
        raise ValueError("locked electron version is not a string")
    semver(version)
    return version


# --- GeckoView ------------------------------------------------------------------------


def geckoview_build(version: str) -> tuple[tuple[int, ...], date, str]:
    """Split ``162.0.20261204170453`` into its Firefox version, build day and build ID."""
    *firefox, build = version.split(".")
    if not firefox or not all(part.isdigit() for part in firefox):
        raise ValueError(f"not a GeckoView release version: {version!r}")
    if not re.fullmatch(r"\d{14}", build):
        raise ValueError(f"no build ID in GeckoView version {version!r}")
    built = date(int(build[:4]), int(build[4:6]), int(build[6:8]))
    return tuple(int(part) for part in firefox), built, build


def _build_order(version: str) -> tuple[tuple[int, ...], str]:
    firefox, _built, build = geckoview_build(version)
    return firefox, build


def geckoview_releases(metadata_xml: str) -> list[str]:
    """Release versions in the Maven metadata. The feed's shape is fixed, so a pattern
    reads it without an XML parser (and without entity expansion)."""
    block = re.search(r"<versions>(.*?)</versions>", metadata_xml, re.DOTALL)
    versions = re.findall(r"<version>\s*([^<\s]+)\s*</version>", block.group(1) if block else "")
    releases = []
    for version in versions:
        try:
            geckoview_build(version)
        except ValueError:
            continue
        releases.append(version)
    if not releases:
        raise FeedError("GeckoView Maven metadata lists no release versions")
    return releases


def _firefox_version(text: str) -> tuple[int, ...] | None:
    if not re.fullmatch(r"\d+(\.\d+)+", text):
        return None
    return tuple(int(part) for part in text.split("."))


def firefox_release_dates(product_details: str) -> dict[str, date]:
    """Firefox release (major and dot) versions and the day each shipped. ESR and beta
    entries are left out: ESR keys end in ``esr`` but their ``version`` field doesn't."""
    releases = json.loads(product_details)["releases"]
    dates: dict[str, date] = {}
    for key, entry in releases.items():
        if not key.startswith("firefox-") or key.endswith("esr"):
            continue
        if entry.get("category") not in {"major", "stability"}:
            continue
        version = entry["version"]
        if _firefox_version(version) is None:
            continue
        dates[version] = date.fromisoformat(entry["date"])
    if not dates:
        raise FeedError("Firefox product details list no releases")
    return dates


def geckoview_shipped(version: str, release_dates: Mapping[str, date]) -> tuple[str, date] | None:
    """The Firefox release that shipped this GeckoView build, or None if it hasn't yet:
    the first release of the same major, at or above its version, on or after the
    build day. GeckoView versions carry no dot-release number, so the build day picks
    between ``162.0`` and ``162.0.1``."""
    firefox, built, _build = geckoview_build(version)
    shipped = []
    for name, day in release_dates.items():
        release = _firefox_version(name)
        if release and release[0] == firefox[0] and release >= firefox and day >= built:
            shipped.append((day, release, name))
    if not shipped:
        return None
    day, _release, name = min(shipped)
    return name, day


def overdue_geckoview(
    pinned: str, releases: Iterable[str], release_dates: Mapping[str, date], today: date
) -> Overdue | None:
    """The newest GeckoView release past the pin that shipped more than a day ago."""
    pin = _build_order(pinned)
    newer = sorted({v for v in releases if _build_order(v) > pin}, key=_build_order, reverse=True)
    for version in newer:
        shipped = geckoview_shipped(version, release_dates)
        if shipped and today - shipped[1] > GRACE:
            firefox, day = shipped
            return Overdue(
                "GeckoView",
                pinned,
                version,
                day,
                f" as Firefox {firefox}; update geckoview in {GECKOVIEW_PIN_FILE}",
            )
    return None


# --- Electron -------------------------------------------------------------------------


def semver(version: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        raise ValueError(f"not a stable Electron version: {version!r}")
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def electron_newer(locked: str, package_document: str) -> list[tuple[str, date]]:
    """Stable releases of the locked major newer than the lock, with their publish day."""
    current = semver(locked)
    document = json.loads(package_document)
    published = document["time"]
    newer = []
    for version in document["versions"]:
        try:
            release = semver(version)
        except ValueError:
            continue  # alpha, beta and nightly builds
        if release[0] == current[0] and release > current:
            stamp = datetime.fromisoformat(published[version].replace("Z", "+00:00"))
            newer.append((version, stamp.astimezone(UTC).date()))
    return sorted(newer, key=lambda item: semver(item[0]), reverse=True)


def due(releases: Iterable[tuple[str, date]], today: date) -> list[tuple[str, date]]:
    """Releases out for more than a day: the only ones whose notes need reading."""
    return [(version, day) for version, day in releases if today - day > GRACE]


def cves(notes: str) -> list[str]:
    return sorted({cve.upper() for cve in re.findall(r"CVE-\d{4}-\d{4,}", notes, re.IGNORECASE)})


# Electron ships Chromium's security fixes as "Backported fixes from upstream ANGLE,
# Chromium, ... and V8." or "Updated Chromium to X.", never naming the CVEs they fix.
UPSTREAM_FIXES = re.compile(
    r"\bbackported fix(?:es)? from upstream\b|\bupdated chromium to\b", re.IGNORECASE
)


def security_fixes(notes: str) -> str:
    """What makes a release a security release, or "" when its notes show nothing."""
    fixed = cves(notes)
    if fixed:
        return f"fixing {', '.join(fixed)}"
    if UPSTREAM_FIXES.search(notes):
        return "with upstream Chromium security fixes its notes don't list by CVE"
    return ""


def overdue_electron(
    locked: str, releases: Iterable[tuple[str, date]], notes: Mapping[str, str], today: date
) -> Overdue | None:
    """The newest release past the lock, out for more than a day, whose notes show
    security fixes: a CVE, upstream backports or a newer Chromium."""
    for version, day in sorted(due(releases, today), key=lambda r: semver(r[0]), reverse=True):
        fixed = security_fixes(notes[version])
        if fixed:
            return Overdue(
                "Electron",
                locked,
                version,
                day,
                f", {fixed}; update electron in frontend/package.json and its lock",
            )
    return None


def release_notes_body(release_json: str) -> str:
    body = json.loads(release_json).get("body")
    return body if isinstance(body, str) else ""


# --- feeds ----------------------------------------------------------------------------


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "raticode-dependency-audit"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body: bytes = response.read()
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise FeedError(f"Could not read {url}: {error}") from error
    return body.decode("utf8")


def check_geckoview(root: Path, today: date, get: Fetch) -> str | None:
    pinned = geckoview_pin((root / GECKOVIEW_PIN_FILE).read_text(encoding="utf8"))
    releases = geckoview_releases(get(GECKOVIEW_METADATA))
    dates = firefox_release_dates(get(FIREFOX_RELEASES))
    overdue = overdue_geckoview(pinned, releases, dates, today)
    if overdue:
        return overdue.message(today)
    print(f"Engine check: GeckoView {pinned} has no release that shipped over a day ago.")
    return None


def check_electron(root: Path, today: date, get: Fetch) -> str | None:
    locked = electron_locked((root / ELECTRON_LOCK_FILE).read_text(encoding="utf8"))
    releases = due(electron_newer(locked, get(ELECTRON_PACKAGE)), today)
    notes = {
        version: release_notes_body(get(ELECTRON_RELEASE_NOTES.format(version=version)))
        for version, _day in releases
    }
    overdue = overdue_electron(locked, releases, notes, today)
    if overdue:
        return overdue.message(today)
    print(f"Engine check: Electron {locked} has no security release that shipped over a day ago.")
    return None


def check(root: Path = ROOT, today: date | None = None, get: Fetch | None = None) -> list[str]:
    """Problems found; empty when both engines are current. Each engine is checked even
    when the other fails, and an unreadable feed or pin is a problem of its own."""
    today = today or datetime.now(UTC).date()
    get = get or fetch
    problems = []
    for engine, run in (("GeckoView", check_geckoview), ("Electron", check_electron)):
        try:
            problem = run(root, today, get)
        except FeedError as error:
            problem = f"{engine} release check failed: {error}"
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            problem = f"{engine} release check failed: {type(error).__name__}: {error}"
        if problem:
            problems.append(problem)
    return problems


def main(root: Path = ROOT) -> int:
    problems = check(root)
    for problem in problems:
        print(f"Engine check: {problem}", file=sys.stderr)
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
