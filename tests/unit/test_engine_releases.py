"""The engine check, run offline against fixture copies of the release feeds."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 10)
PIN_161 = "161.0.20261120143012"
RELEASE_162 = "162.0.20261204170453"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "engine_releases", REPO / "scripts/engine_releases.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


engines = _load()


def maven(*versions: str) -> str:
    listed = "".join(f"\n      <version>{version}</version>" for version in versions)
    return (
        "<?xml version='1.0' encoding='utf-8'?>\n<metadata>\n"
        "  <groupId>org.mozilla.geckoview</groupId>\n  <artifactId>geckoview</artifactId>\n"
        f"  <versioning>\n    <latest>{versions[-1]}</latest>\n"
        f"    <release>{versions[-1]}</release>\n    <versions>{listed}\n    </versions>\n"
        "    <lastUpdated>20261208133030</lastUpdated>\n  </versioning>\n</metadata>\n"
    )


def product_details(*releases: tuple[str, str, date]) -> str:
    """Releases as (key suffix, category, day), shaped like product-details firefox.json."""
    entries = {}
    for name, category, day in releases:
        entries[f"firefox-{name}"] = {
            "build_number": 1,
            "category": category,
            "date": day.isoformat(),
            "description": None,
            "is_security_driven": False,
            "product": "firefox",
            # ESR keys end in "esr" but their version field doesn't.
            "version": name.removesuffix("esr"),
        }
    return json.dumps({"releases": entries})


def npm_document(*releases: tuple[str, date]) -> str:
    return json.dumps(
        {
            "name": "electron",
            "versions": {version: {"version": version} for version, _day in releases},
            "time": {version: f"{day.isoformat()}T18:21:07.123Z" for version, day in releases},
        }
    )


def release(body: str | None) -> str:
    return json.dumps({"tag_name": "v0", "body": body})


def notes_url(version: str) -> str:
    return str(engines.ELECTRON_RELEASE_NOTES.format(version=version))


def project(tmp_path: Path, geckoview: str = PIN_161, electron: str = "45.6.1") -> Path:
    versions = tmp_path / engines.GECKOVIEW_PIN_FILE
    versions.parent.mkdir(parents=True)
    versions.write_text(
        f'[versions]\nagp = "9.5.0"\ngeckoview = "{geckoview}"\n\n[libraries]\n', encoding="utf8"
    )
    lock = tmp_path / engines.ELECTRON_LOCK_FILE
    lock.parent.mkdir(parents=True)
    lock.write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {"node_modules/electron": {"version": electron, "dev": True}},
            }
        ),
        encoding="utf8",
    )
    return tmp_path


def feeds(
    *,
    geckoview: tuple[str, ...] = (PIN_161,),
    firefox: tuple[tuple[str, str, date], ...] = (("161.0", "major", date(2026, 11, 24)),),
    electron: tuple[tuple[str, date], ...] = (("45.6.1", date(2026, 11, 30)),),
    notes: dict[str, str | None] | None = None,
) -> tuple[Callable[[str], str], list[str]]:
    served = {
        engines.GECKOVIEW_METADATA: maven(*geckoview),
        engines.FIREFOX_RELEASES: product_details(*firefox),
        engines.ELECTRON_PACKAGE: npm_document(*electron),
        **{notes_url(version): release(body) for version, body in (notes or {}).items()},
    }
    asked: list[str] = []

    def get(url: str) -> str:
        asked.append(url)
        if url not in served:
            raise engines.FeedError(f"Could not read {url}: HTTP Error 404: Not Found")
        return served[url]

    return get, asked


def test_geckoview_pin_behind_a_release_shipped_two_days_earlier_fails_naming_both(
    tmp_path: Path,
) -> None:
    get, _asked = feeds(
        geckoview=(PIN_161, RELEASE_162),
        firefox=(
            ("161.0", "major", date(2026, 11, 24)),
            ("162.0", "major", TODAY - timedelta(days=2)),
        ),
    )
    problems = engines.check(project(tmp_path), TODAY, get)
    assert len(problems) == 1
    assert PIN_161 in problems[0] and RELEASE_162 in problems[0]
    assert "Firefox 162.0" in problems[0] and "2026-12-08" in problems[0]


@pytest.mark.parametrize("age", [0, 1])
def test_geckoview_release_shipped_today_or_yesterday_passes(tmp_path: Path, age: int) -> None:
    get, _asked = feeds(
        geckoview=(PIN_161, RELEASE_162),
        firefox=(
            ("161.0", "major", date(2026, 11, 24)),
            ("162.0", "major", TODAY - timedelta(days=age)),
        ),
    )
    assert engines.check(project(tmp_path), TODAY, get) == []


def test_geckoview_build_not_in_product_details_yet_passes() -> None:
    dates = {"161.0": date(2026, 11, 24)}
    assert engines.overdue_geckoview(PIN_161, [PIN_161, RELEASE_162], dates, TODAY) is None


def test_geckoview_current_pin_passes() -> None:
    dates = {"162.0": date(2026, 12, 8)}
    assert engines.overdue_geckoview(RELEASE_162, [PIN_161, RELEASE_162], dates, TODAY) is None


def test_geckoview_newer_build_of_the_same_major_ships_as_the_next_dot_release() -> None:
    # GeckoView versions carry no dot-release number: the build day says which release.
    dot_build = "162.0.20261214093000"
    dates = {
        "162.0": date(2026, 12, 8),
        "162.0.1": date(2026, 12, 16),
        "163.0": date(2026, 12, 22),
    }
    assert engines.geckoview_shipped(RELEASE_162, dates) == ("162.0", date(2026, 12, 8))
    assert engines.geckoview_shipped(dot_build, dates) == ("162.0.1", date(2026, 12, 16))
    releases = [RELEASE_162, dot_build]
    assert engines.overdue_geckoview(RELEASE_162, releases, dates, date(2026, 12, 17)) is None
    overdue = engines.overdue_geckoview(RELEASE_162, releases, dates, date(2026, 12, 18))
    assert overdue and (overdue.pinned, overdue.newer) == (RELEASE_162, dot_build)
    assert "Firefox 162.0.1" in overdue.message(date(2026, 12, 18))


def test_geckoview_names_the_newest_release_that_has_shipped() -> None:
    # 163.0 is on Maven but hasn't shipped; 162.0 has, and the pin is behind it.
    releases = [PIN_161, RELEASE_162, "163.0.20261218120000"]
    dates = {"161.0": date(2026, 11, 24), "162.0": date(2026, 12, 8)}
    overdue = engines.overdue_geckoview(PIN_161, releases, dates, TODAY)
    assert overdue and overdue.newer == RELEASE_162


def test_firefox_dates_leave_out_esr_beta_and_other_products() -> None:
    dates = engines.firefox_release_dates(
        product_details(
            ("162.0", "major", date(2026, 12, 8)),
            ("162.0.1esr", "stability", date(2026, 12, 1)),
            ("162.0b9", "dev", date(2026, 12, 1)),
            ("153.9.0esr", "esr", date(2026, 12, 8)),
        )
    )
    assert dates == {"162.0": date(2026, 12, 8)}


def test_geckoview_releases_skip_versions_without_a_build_id() -> None:
    assert engines.geckoview_releases(maven("62.0", PIN_161, "nightly-thing")) == [PIN_161]
    with pytest.raises(engines.FeedError):
        engines.geckoview_releases("<html>Service unavailable</html>")


def test_electron_cve_patch_out_for_more_than_a_day_fails_naming_both(tmp_path: Path) -> None:
    get, _asked = feeds(
        electron=(
            ("45.6.1", date(2026, 11, 30)),
            ("45.6.2", TODAY - timedelta(days=2)),
            ("45.6.3", TODAY - timedelta(days=3)),
        ),
        notes={
            "45.6.2": "## Fixes\n* Fixed a crash when closing a window.",
            "45.6.3": "## Security\n* Backported fix for CVE-2026-13579.\n"
            "* Backported fix for CVE-2026-2468 and cve-2026-13579.",
        },
    )
    problems = engines.check(project(tmp_path, geckoview=PIN_161), TODAY, get)
    assert len(problems) == 1
    assert "Electron 45.6.1 is behind 45.6.3" in problems[0]
    assert "CVE-2026-13579, CVE-2026-2468" in problems[0]


# Electron 45.7.0's real release notes (9 Dec 2026): 84 upstream security backports, no CVE.
NOTES_45_7_0 = """# Release Notes for v45.7.0

## Other Changes

* Backported fixes from upstream ANGLE, Chromium, Dawn, icu, Skia, V8 and WebRTC. [#56260](https://github.com/electron/electron/pull/56260)

## Documentation

 * Documentation changes: [#56057](https://github.com/electron/electron/pull/56057)
"""


@pytest.mark.parametrize(
    "notes",
    [NOTES_45_7_0, "## Other Changes\n* Updated Chromium to 156.0.8078.129. [#56144]"],
)
def test_electron_upstream_backports_without_a_cve_still_count_as_a_security_release(
    tmp_path: Path, notes: str
) -> None:
    """Electron lists Chromium's security fixes as upstream backports, never by CVE, so a
    lock behind such a release for more than a day must fail like a CVE fix does."""
    get, _asked = feeds(
        electron=(("45.6.1", date(2026, 11, 30)), ("45.7.0", TODAY - timedelta(days=2))),
        notes={"45.7.0": notes},
    )
    problems = engines.check(project(tmp_path), TODAY, get)
    assert len(problems) == 1
    assert "Electron 45.6.1 is behind 45.7.0" in problems[0]
    assert "upstream Chromium security fixes" in problems[0]


def test_electron_skips_other_majors_prereleases_and_fresh_or_non_cve_patches(
    tmp_path: Path,
) -> None:
    get, asked = feeds(
        electron=(
            ("44.9.9", TODAY - timedelta(days=9)),
            ("45.6.1", date(2026, 11, 30)),
            ("45.6.2", TODAY - timedelta(days=4)),
            ("45.7.0", TODAY - timedelta(days=1)),
            ("46.0.0-beta.3", TODAY - timedelta(days=5)),
            ("46.0.1", TODAY - timedelta(days=5)),
        ),
        notes={"45.6.2": "## Fixes\n* Fixed menus.", "45.7.0": None},
    )
    assert engines.check(project(tmp_path), TODAY, get) == []
    # Only releases out for more than a day need their notes read.
    assert [url for url in asked if "api.github.com" in url] == [notes_url("45.6.2")]


def test_electron_newer_reads_publish_days_in_utc() -> None:
    document = json.dumps(
        {
            "versions": {"45.6.1": {}, "45.6.2": {}},
            "time": {"45.6.1": "2026-11-30T01:00:00.000Z", "45.6.2": "2026-12-07T23:59:00.000Z"},
        }
    )
    assert engines.electron_newer("45.6.1", document) == [("45.6.2", date(2026, 12, 7))]


@pytest.mark.parametrize(
    "broken",
    [
        "missing-maven",
        "missing-firefox",
        "missing-npm",
        "missing-notes",
        "bad-json",
        "no-publish-time",
    ],
)
def test_a_feed_that_cannot_be_read_fails(tmp_path: Path, broken: str) -> None:
    get, _asked = feeds(
        electron=(("45.6.1", date(2026, 11, 30)), ("45.6.2", TODAY - timedelta(days=3))),
        notes={"45.6.2": "Nothing about security."},
    )

    def faulty(url: str) -> str:
        text = get(url)
        if broken == "missing-maven" and url == engines.GECKOVIEW_METADATA:
            raise engines.FeedError(f"Could not read {url}: timed out")
        if broken == "missing-firefox" and url == engines.FIREFOX_RELEASES:
            raise engines.FeedError(f"Could not read {url}: HTTP Error 503")
        if broken == "missing-npm" and url == engines.ELECTRON_PACKAGE:
            raise engines.FeedError(f"Could not read {url}: connection refused")
        if broken == "missing-notes" and "api.github.com" in url:
            raise engines.FeedError(f"Could not read {url}: HTTP Error 403: rate limit")
        if broken == "bad-json" and url == engines.FIREFOX_RELEASES:
            return "<html>Bad gateway</html>"
        if broken == "no-publish-time" and url == engines.ELECTRON_PACKAGE:
            return json.dumps({"versions": {"45.6.2": {}}, "time": {}})
        return text

    problems = engines.check(project(tmp_path), TODAY, faulty)
    gecko_feeds = {"missing-maven", "missing-firefox", "bad-json"}
    engine = "GeckoView" if broken in gecko_feeds else "Electron"
    assert len(problems) == 1
    assert problems[0].startswith(f"{engine} release check failed")


def test_an_unreadable_pin_fails(tmp_path: Path) -> None:
    get, _asked = feeds()
    root = project(tmp_path)
    (root / engines.ELECTRON_LOCK_FILE).write_text('{"packages": {}}', encoding="utf8")
    problems = engines.check(root, TODAY, get)
    assert len(problems) == 1 and problems[0].startswith("Electron release check failed")


def test_fetch_failures_become_feed_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise OSError("Network is unreachable")

    monkeypatch.setattr(engines.urllib.request, "urlopen", refuse)
    with pytest.raises(engines.FeedError, match="maven.mozilla.org"):
        engines.fetch(engines.GECKOVIEW_METADATA)


def test_reads_the_repository_pins() -> None:
    pin = engines.geckoview_pin((REPO / engines.GECKOVIEW_PIN_FILE).read_text(encoding="utf8"))
    locked = engines.electron_locked((REPO / engines.ELECTRON_LOCK_FILE).read_text(encoding="utf8"))
    assert engines.geckoview_build(pin)[0][0] >= 162
    assert engines.semver(locked)[0] >= 45
