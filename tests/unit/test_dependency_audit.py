from __future__ import annotations

import importlib.util
import json
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import pytest

GECKOVIEW = "162.0.20261204170453"


@pytest.fixture
def audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    script = Path(__file__).resolve().parents[2] / "scripts/audit-dependencies.py"
    spec = importlib.util.spec_from_file_location("dependency_audit", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    # Engine pins with release feeds that have nothing newer, so the engine check passes
    # offline unless a test changes a feed.
    engines = module.engine_releases
    versions = tmp_path / engines.GECKOVIEW_PIN_FILE
    versions.parent.mkdir(parents=True)
    versions.write_text(f'[versions]\ngeckoview = "{GECKOVIEW}"\n')
    module.feeds = {
        engines.GECKOVIEW_METADATA: (
            f"<metadata><versioning><versions><version>{GECKOVIEW}</version>"
            "</versions></versioning></metadata>"
        ),
        engines.FIREFOX_RELEASES: json.dumps(
            {
                "releases": {
                    "firefox-162.0": {"category": "major", "date": "2026-12-08", "version": "162.0"}
                }
            }
        ),
        engines.ELECTRON_PACKAGE: json.dumps(
            {"versions": {"45.6.1": {}}, "time": {"45.6.1": "2026-11-30T10:00:00.000Z"}}
        ),
    }

    def get(url: str) -> str:
        if url not in module.feeds:
            raise engines.FeedError(f"Could not read {url}: HTTP Error 404")
        return str(module.feeds[url])

    monkeypatch.setattr(engines, "fetch", get)
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/package-lock.json").write_text(
        json.dumps(
            {"lockfileVersion": 3, "packages": {"node_modules/electron": {"version": "45.6.1"}}}
        )
    )
    (tmp_path / "uv.lock").write_text(
        "\n".join(
            f'[[package]]\nname = "{name}"\nversion = "{version}"\n'
            f'source = {{ {source} = "https://example.invalid" }}'
            for name, version, source in [
                ("per-os-pin", "0.3.44", "registry"),
                ("per-os-pin", "0.3.45", "registry"),
                ("example", "1.0", "registry"),
                ("example", "1.0", "registry"),
                ("local-project", "1.0", "editable"),
            ]
        )
    )
    return module


@pytest.mark.parametrize("vulnerable_batch", [None, 0, 1])
def test_audit_checks_every_locked_version_and_preserves_advisories(
    audit: Any, monkeypatch: pytest.MonkeyPatch, vulnerable_batch: int | None
) -> None:
    batches: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert "--no-deps" in command and "--disable-pip" in command
        requirements = Path(command[command.index("--requirement") + 1]).read_text().splitlines()
        assert len({item.split("==")[0] for item in requirements}) == len(requirements)
        vulnerable = len(batches) == vulnerable_batch
        batches.append(requirements)
        dependencies: list[dict[str, Any]] = [
            {"name": name, "version": version, "vulns": []}
            for name, version in (item.split("==") for item in requirements)
        ]
        if vulnerable:
            dependencies[0]["vulns"] = [{"id": "TEST-ADVISORY", "fix_versions": []}]
        Path(command[command.index("--output") + 1]).write_text(
            json.dumps({"dependencies": dependencies, "fixes": []})
        )
        return subprocess.CompletedProcess(command, int(vulnerable))

    monkeypatch.setattr(audit.subprocess, "run", run)
    assert audit.main() == int(vulnerable_batch is not None)
    expected = {"example==1.0", "per-os-pin==0.3.44", "per-os-pin==0.3.45"}
    assert len(batches) == 2
    assert {item for batch in batches for item in batch} == expected
    evidence = audit.ROOT / "audit-evidence"
    assert set((evidence / "python-lock-inventory.txt").read_text().splitlines()) == expected
    report = json.loads((evidence / "python-audit.json").read_text())
    assert {f"{item['name']}=={item['version']}" for item in report["dependencies"]} == expected
    assert sum(bool(item["vulns"]) for item in report["dependencies"]) == int(
        vulnerable_batch is not None
    )
    assert (evidence / "npm-lock-inventory.json").exists()


@pytest.mark.parametrize("failure", ["missing", "invalid", "incomplete", "skipped", "exit"])
def test_audit_failures_cannot_reuse_clean_evidence(
    audit: Any, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    evidence = audit.ROOT / "audit-evidence"
    evidence.mkdir()
    output = evidence / "python-audit.json"
    output.write_text('{"dependencies": [], "fixes": []}')

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        report = Path(command[command.index("--output") + 1])
        if failure == "invalid":
            report.write_text("not JSON")
        elif failure != "missing":
            dependencies: list[dict[str, Any]] = [
                {"name": name, "version": version, "vulns": []}
                for name, version in (
                    item.split("==")
                    for item in Path(command[command.index("--requirement") + 1])
                    .read_text()
                    .splitlines()
                )
            ]
            if failure == "incomplete":
                dependencies.pop()
            elif failure == "skipped":
                dependencies[0]["skip_reason"] = "Unavailable"
            report.write_text(json.dumps({"dependencies": dependencies, "fixes": []}))
        return subprocess.CompletedProcess(command, 1 if failure in {"missing", "exit"} else 0)

    monkeypatch.setattr(audit.subprocess, "run", run)
    assert audit.main() == 1
    if failure == "exit":
        assert len(json.loads(output.read_text())["dependencies"]) == 3
    else:
        assert not output.exists()


@pytest.mark.parametrize("engine", [None, "geckoview", "electron", "unreadable"])
def test_audit_fails_when_the_engine_check_fails_or_a_feed_cannot_be_read(
    audit: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    engine: str | None,
) -> None:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        requirements = Path(command[command.index("--requirement") + 1]).read_text().splitlines()
        Path(command[command.index("--output") + 1]).write_text(
            json.dumps(
                {
                    "dependencies": [
                        {"name": name, "version": version, "vulns": []}
                        for name, version in (item.split("==") for item in requirements)
                    ],
                    "fixes": [],
                }
            )
        )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(audit.subprocess, "run", run)
    engines = audit.engine_releases
    long_ago = "2026-01-05"
    if engine == "geckoview":
        newer = "163.0.20260101120000"
        audit.feeds[engines.GECKOVIEW_METADATA] = (
            f"<metadata><versioning><versions><version>{GECKOVIEW}</version>"
            f"<version>{newer}</version></versions></versioning></metadata>"
        )
        audit.feeds[engines.FIREFOX_RELEASES] = json.dumps(
            {
                "releases": {
                    "firefox-163.0": {"category": "major", "date": long_ago, "version": "163.0"}
                }
            }
        )
    elif engine == "electron":
        audit.feeds[engines.ELECTRON_PACKAGE] = json.dumps(
            {
                "versions": {"45.6.1": {}, "45.6.2": {}},
                "time": {"45.6.1": f"{long_ago}T10:00:00Z", "45.6.2": f"{long_ago}T11:00:00Z"},
            }
        )
        audit.feeds[engines.ELECTRON_RELEASE_NOTES.format(version="45.6.2")] = json.dumps(
            {"body": "## Security\n* Backported fix for CVE-2026-0001."}
        )
    elif engine == "unreadable":
        del audit.feeds[engines.FIREFOX_RELEASES]

    assert audit.main() == int(engine is not None)
    errors = capsys.readouterr().err
    if engine == "geckoview":
        assert f"GeckoView {GECKOVIEW} is behind {newer}" in errors
    elif engine == "electron":
        assert "Electron 45.6.1 is behind 45.6.2" in errors and "CVE-2026-0001" in errors
    elif engine == "unreadable":
        assert "GeckoView release check failed" in errors and engines.FIREFOX_RELEASES in errors
    else:
        assert "Engine check" not in errors


@pytest.mark.parametrize(
    ("exception", "fails"),
    [
        (None, True),
        ({"version": "1.0", "expires": "2027-01-31"}, False),
        ({"version": "1.0", "expires": "2026-12-01"}, True),
        ({"version": "0.9", "expires": "2027-01-31"}, True),
    ],
)
def test_a_reviewed_exception_allows_only_its_advisory_version_and_dates(
    audit: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    exception: dict[str, str] | None,
    fails: bool,
) -> None:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        requirements = Path(command[command.index("--requirement") + 1]).read_text().splitlines()
        dependencies: list[dict[str, Any]] = [
            {"name": name, "version": version, "vulns": []}
            for name, version in (item.split("==") for item in requirements)
        ]
        for item in dependencies:
            if item["name"] == "example":
                item["vulns"] = [
                    {"id": "CVE-2026-1", "aliases": ["GHSA-test-test-test"], "fix_versions": []}
                ]
        Path(command[command.index("--output") + 1]).write_text(
            json.dumps({"dependencies": dependencies, "fixes": []})
        )
        return subprocess.CompletedProcess(command, int(any(i["vulns"] for i in dependencies)))

    monkeypatch.setattr(audit.subprocess, "run", run)
    monkeypatch.setattr(audit, "today", lambda: date(2026, 12, 21))
    if exception is not None:
        (audit.ROOT / audit.EXCEPTIONS_FILE).write_text(
            json.dumps(
                {
                    "exceptions": [
                        {
                            "advisory": "GHSA-test-test-test",
                            "package": "Example",
                            "reason": "Not reachable from Raticode.",
                            **exception,
                        }
                    ]
                }
            )
        )

    assert audit.main() == int(fails)
    errors = capsys.readouterr().err
    if exception is None or exception["version"] != "1.0":
        assert "CVE-2026-1 in example 1.0 has no reviewed exception." in errors
    elif fails:
        assert "expired on 2026-12-01" in errors
    # The published evidence still lists the advisory, allowed or not.
    report = json.loads((audit.ROOT / "audit-evidence/python-audit.json").read_text())
    assert [v["id"] for d in report["dependencies"] for v in d["vulns"]] == ["CVE-2026-1"]


def test_an_exception_never_outlives_a_fix_a_second_copy_or_a_missing_reason(audit: Any) -> None:
    advisory = {"id": "CVE-2026-137940", "aliases": ["GHSA-rr9w-vmjp-9cg9"], "fix_versions": []}
    pillow = [{"name": "Pillow", "version": "13.0.0", "vulns": [advisory]}]
    entry = {
        "advisory": "GHSA-rr9w-vmjp-9cg9",
        "package": "pillow",
        "version": "13.0.0",
        "reason": "ImageMath is never called.",
        "expires": "2027-01-31",
    }
    day = date(2026, 12, 22)
    assert audit.unexcused(pillow, [entry], day) == []
    # A fix shipped: the exception no longer covers the advisory, so the release relocks.
    fixed = [{**pillow[0], "vulns": [{**advisory, "fix_versions": ["13.0.1"]}]}]
    assert audit.unexcused(fixed, [entry], day) == [
        "GHSA-rr9w-vmjp-9cg9 in pillow 13.0.0 is fixed in 13.0.1: "
        "relock to the fix instead of keeping its exception."
    ]
    # A second copy with a later expiry can't hide the first one's expiry.
    expired = {**entry, "expires": "2026-12-01"}
    failures = audit.unexcused(pillow, [expired, {**entry, "expires": "2099-01-01"}], day)
    assert "The exception for GHSA-rr9w-vmjp-9cg9 in pillow 13.0.0 is listed twice." in failures
    assert any("expired on 2026-12-01" in failure for failure in failures)
    # Every exception says why the advisory can't reach Raticode.
    for reason in (None, "", "   "):
        unexplained = {**entry, "reason": reason}
        assert audit.unexcused(pillow, [unexplained], day) == [
            "The exception for GHSA-rr9w-vmjp-9cg9 in pillow 13.0.0 gives no reason."
        ]


def test_the_projects_python_exceptions_are_explained_exact_and_short_lived() -> None:
    path = Path(__file__).resolve().parents[2] / "python-audit-exceptions.json"
    for item in json.loads(path.read_text(encoding="utf8"))["exceptions"]:
        assert item["advisory"].startswith("GHSA-")
        assert item["package"] and item["version"] and len(item["reason"]) > 40
        assert date.fromisoformat(item["expires"]) <= date(2027, 3, 1)
