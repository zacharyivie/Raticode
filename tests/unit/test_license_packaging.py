from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "collect_licenses", ROOT / "scripts/collect-licenses.py"
)
assert spec and spec.loader
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


@pytest.fixture
def license_build(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "LICENSE").write_text("Application license")
    (root / "packaging/licenses").mkdir(parents=True)
    (root / "packaging/licenses/README.md").write_text("Source information")
    (root / "LICENSE.txt").write_text("Python license")
    (root / "uv.lock").write_text(
        "\n".join(
            f'[[package]]\nname = "{name}"\nversion = "1"'
            for name in ("raticode", "pyinstaller", "pyinstaller-hooks-contrib", "example")
        )
    )
    distributions = {}
    for name in ("raticode", "pyinstaller", "pyinstaller-hooks-contrib", "example"):
        location = root / name
        location.mkdir()
        (location / "LICENSE").write_text(f"{name} license")
        distributions[name] = SimpleNamespace(
            metadata={"Name": name, "License-Expression": "MIT"},
            version="1",
            files=[Path("LICENSE")],
            requires=["example"] if name == "raticode" else [],
            locate_file=lambda file, location=location: location / file,
        )
    package = root / "frontend/node_modules/example-js"
    (package / "deps").mkdir(parents=True)
    (package / "package.json").write_text(
        json.dumps(
            {
                "name": "example-js",
                "version": "2",
                "license": "MIT",
            }
        )
    )
    (package / "LICENSE").write_text("JS notice")
    (package / "deps/LICENSES.native.html").write_text("Native notices")
    (root / "frontend/package-lock.json").write_text(
        json.dumps(
            {
                "packages": {
                    "": {"name": "app"},
                    "node_modules/example-js": {"version": "2", "license": "MIT"},
                    "node_modules/platform-only": {"version": "3", "optional": True},
                }
            }
        )
    )
    (root / "packaging/licenses/reviewed.json").write_text(
        json.dumps(
            {
                "python": {name: {"version": "1", "license": "MIT"} for name in distributions},
                "npm": {"example-js@2": {"version": "2", "license": "MIT"}},
            }
        )
    )
    monkeypatch.setattr(collector, "ROOT", root)
    monkeypatch.setattr(collector.sysconfig, "get_path", lambda name: str(root))
    monkeypatch.setattr(collector.metadata, "distribution", distributions.__getitem__)
    monkeypatch.setattr(collector.metadata, "distributions", lambda: distributions.values())
    return root, distributions, tmp_path / "bundle"


def test_bundle_keeps_native_notices_and_exact_versions(license_build):
    root, _, output = license_build
    collector.collect(output)
    inventory = json.loads((output / "inventory.json").read_text())
    assert {(row["name"], row["version"]) for row in inventory} == {
        ("example", "1"),
        ("example-js", "2"),
        ("pyinstaller", "1"),
        ("pyinstaller-hooks-contrib", "1"),
    }
    assert any(path.read_text() == "Native notices" for path in output.rglob("*.html"))
    assert (output / "PYTHON-LICENSE.txt").read_text() == "Python license"
    stale = output / "stale-license"
    stale.touch()
    collector.collect(output)
    assert not stale.exists()


def test_bundle_rejects_python_lock_drift(license_build):
    _, distributions, output = license_build
    distributions["example"].version = "2"
    with pytest.raises(ValueError, match="Python lock mismatch"):
        collector.collect(output)


def test_bundle_rejects_npm_lock_drift(license_build):
    root, _, output = license_build
    manifest = root / "frontend/node_modules/example-js/package.json"
    manifest.write_text('{"name":"example-js","version":"9"}')
    with pytest.raises(ValueError, match="npm lock mismatch"):
        collector.collect(output)


def test_bundle_rejects_missing_notice_instead_of_accepting_a_readme(license_build):
    root, _, output = license_build
    package = root / "frontend/node_modules/example-js"
    (package / "LICENSE").unlink()
    (package / "deps/LICENSES.native.html").unlink()
    (package / "README.md").write_text("Declared MIT, but no terms")
    with pytest.raises(ValueError, match="Missing npm license text"):
        collector.collect(output)


def test_bundle_preserves_full_license_in_python_metadata(license_build):
    _, distributions, output = license_build
    distributions["example"].files = []
    text = "Full license text " * 30
    distributions["example"].metadata["License"] = text
    collector.collect(output)
    assert (output / "python/example-1/LICENSE").read_text() == text


def test_bundle_requires_review_when_license_expression_changes(license_build):
    root, _, output = license_build
    manifest = root / "frontend/node_modules/example-js/package.json"
    manifest.write_text('{"name":"example-js","version":"2","license":"UNKNOWN"}')
    with pytest.raises(ValueError, match="License review required"):
        collector.collect(output)


def test_bundle_rejects_tampered_mpl_source(license_build, monkeypatch):
    import io

    root, distributions, output = license_build
    example = distributions.pop("example")
    example.metadata["Name"] = "certifi"
    distributions["certifi"] = example
    distributions["raticode"].requires = ["certifi"]
    lock = root / "uv.lock"
    lock.write_text(
        lock.read_text().replace('name = "example"', 'name = "certifi"')
        + '\nsdist = { url = "https://example.test/certifi.tar.gz", hash = "sha256:bad" }\n'
    )
    policy = root / "packaging/licenses/reviewed.json"
    values = json.loads(policy.read_text())
    values["python"]["certifi"] = values["python"].pop("example")
    policy.write_text(json.dumps(values))
    monkeypatch.setattr(
        collector.urllib.request, "urlopen", lambda *args, **kwargs: io.BytesIO(b"tampered")
    )
    with pytest.raises(ValueError, match="Source hash mismatch"):
        collector.collect(output)


def test_cli_exports_embedded_notices_without_overwriting(tmp_path, monkeypatch):
    import sys

    from typer.testing import CliRunner

    from gofer.cli.main import app

    bundle = tmp_path / "frozen/third-party-licenses"
    bundle.mkdir(parents=True)
    (bundle / "inventory.json").write_text('[{"name":"example","version":"1"}]')
    (bundle / "LICENSE").write_text("License terms")
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle.parent), raising=False)
    target = tmp_path / "exported"
    runner = CliRunner()
    result = runner.invoke(app, ["licenses", "--output", str(target)])
    assert result.exit_code == 0, result.output
    assert (target / "LICENSE").read_text() == "License terms"
    (target / "LICENSE").write_text("Existing user file")
    result = runner.invoke(app, ["licenses", "--output", str(target)])
    assert result.exit_code == 1
    assert (target / "LICENSE").read_text() == "Existing user file"


def test_cli_reports_missing_bundle(tmp_path, monkeypatch):
    import sys

    from typer.testing import CliRunner

    from gofer.cli.main import app

    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    result = CliRunner().invoke(app, ["licenses", "--output", str(tmp_path / "export")])
    assert result.exit_code == 1
    assert "License bundle is missing" in result.output


def test_bundle_handles_platform_specific_locked_versions(license_build):
    root, distributions, output = license_build
    with (root / "uv.lock").open("a") as lock:
        lock.write('\n[[package]]\nname = "example"\nversion = "2"\n')
    # A later platform variant must not mask the installed version.
    collector.collect(output)
    distributions["example"].version = "2"
    policy_path = root / "packaging/licenses/reviewed.json"
    policy = json.loads(policy_path.read_text())
    policy["python"]["example@2"] = {"version": "2", "license": "MIT"}
    policy_path.write_text(json.dumps(policy))
    collector.collect(output)
    assert (output / "python/example-2").is_dir()


def test_every_shipped_python_package_has_a_review_for_its_locked_version():
    """A dependency update must update its license review, or the release bundle fails."""
    import tomllib

    reviews = json.loads((ROOT / "packaging/licenses/reviewed.json").read_text())["python"]
    packages: dict[str, list[dict[str, Any]]] = {}
    for package in tomllib.loads((ROOT / "uv.lock").read_text())["package"]:
        packages.setdefault(package["name"], []).append(package)
    # The same closure collect-licenses.py bundles, read from the lock instead of an install.
    pending = [("raticode", ("xlsx",)), ("pyinstaller", ()), ("pyinstaller-hooks-contrib", ())]
    seen: set[tuple[str, tuple[str, ...]]] = set()
    while pending:
        name, extras = pending.pop()
        if (name, extras) in seen:
            continue
        seen.add((name, extras))
        for package in packages.get(name, []):
            dependencies = list(package.get("dependencies", []))
            for extra in extras:
                dependencies += package.get("optional-dependencies", {}).get(extra, [])
            pending += [(item["name"], tuple(item.get("extra", []))) for item in dependencies]

    unreviewed = []
    for name in sorted({name for name, _ in seen} - {"raticode"}):
        versions = [package["version"] for package in packages[name]]
        reviewed = [
            version
            for version in versions
            if (reviews.get(f"{name}@{version}") or reviews.get(name) or {}).get("version")
            == version
        ]
        # Packages locked at several versions differ by Python version or platform;
        # only one of them ships with a given build.
        if not reviewed or (len(versions) == 1 and reviewed != versions):
            unreviewed.append(f"{name} {', '.join(versions)}")
    assert unreviewed == []


def test_the_shipped_electron_carries_chromiums_december_security_fixes_and_has_a_review():
    """Electron 45.6.1 brought Chromium 156.0.8078.129, whose 1 December 2026 update fixed 151
    security bugs (15 critical); 45.7.0 (9 December) adds 84 more upstream backports to
    ANGLE, Chromium, Dawn, Skia, V8 and WebRTC; 45.8.0 (16 December) backports more ANGLE,
    Chromium, Dawn, PDFium, Skia and V8 fixes with Chromium 156.0.8078.149, 45.8.1
    (17 December) moves to Chromium 156.0.8078.157, and 45.8.2 (18 December) moves to
    Chromium 156.0.8078.159, whose 17 December update fixed 17 security bugs (1 critical,
    13 high). The app must not ship an older Electron, and the release's license check must
    name the locked version."""
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text())
    locked = lock["packages"]["node_modules/electron"]["version"]
    wanted = lock["packages"][""]["devDependencies"]["electron"]
    manifest = json.loads((ROOT / "frontend/package.json").read_text())

    def parts(version: str) -> tuple[int, ...]:
        return tuple(int(part) for part in version.lstrip("^~").split("."))

    assert parts(locked) >= (45, 8, 2)
    # A fresh install can't resolve the range to an Electron without those fixes.
    assert parts(wanted) >= (45, 8, 2)
    assert manifest["devDependencies"]["electron"] == wanted
    reviews = json.loads((ROOT / "packaging/licenses/reviewed.json").read_text())["npm"]
    assert reviews.get(f"electron@{locked}", {}).get("version") == locked


def test_the_shipped_dompurify_has_the_safe_for_templates_fix_and_a_review():
    """GHSA-hrxw-jjj6-2g2j (CVE-2026-144292): DOMPurify before 3.5.0 can return template-safe
    output that turns back into a template expression when reparsed. It ships with the app
    (Monaco's hovers use it), and the override covers Monaco's own pinned copy too."""
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text())
    manifest = json.loads((ROOT / "frontend/package.json").read_text())
    copies = {
        path: entry["version"]
        for path, entry in lock["packages"].items()
        if path.endswith("node_modules/dompurify")
    }
    assert copies == {"node_modules/dompurify": copies["node_modules/dompurify"]}
    locked = copies["node_modules/dompurify"]
    assert tuple(int(part) for part in locked.split(".")) >= (3, 5, 0)
    assert manifest["overrides"]["dompurify"] == f"^{locked}"
    reviews = json.loads((ROOT / "packaging/licenses/reviewed.json").read_text())["npm"]
    assert reviews.get(f"dompurify@{locked}", {}).get("version") == locked


def test_every_semver_copy_has_the_range_redos_fix_and_the_shipped_one_a_review():
    """GHSA-rfgr-cjwv-66j6 (CVE-2026-137201, 15 December 2026): semver before 5.7.3, 6.3.2
    and 7.8.6 takes quadratic time to parse a crafted version range. electron-updater ships
    with the app and pins its own semver ~7.7.3, so the overrides lift every copy, that one
    included, to a fixed release of its major."""
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text())
    fixed = {5: (5, 7, 3), 6: (6, 3, 2), 7: (7, 8, 6)}
    copies = {
        path: tuple(int(part) for part in entry["version"].split("."))
        for path, entry in lock["packages"].items()
        if path.endswith("node_modules/semver")
    }
    assert copies
    assert {path: v for path, v in copies.items() if v < fixed[v[0]]} == {}
    shipped = lock["packages"]["node_modules/electron-updater/node_modules/semver"]["version"]
    reviews = json.loads((ROOT / "packaging/licenses/reviewed.json").read_text())["npm"]
    assert reviews.get(f"semver@{shipped}", {}).get("version") == shipped


def test_the_build_tools_axios_has_its_december_fix():
    """GHSA-6746-99mh-37fc (CVE-2026-139876, 22 December 2026): axios before 1.21.0 can throw
    an uncaught exception while it cleans up a fetch signal. Only wait-on uses it, in the
    development scripts, but the release audit counts build tools too."""
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text())
    copies = {
        path: entry
        for path, entry in lock["packages"].items()
        if path.endswith("node_modules/axios")
    }
    assert copies
    for path, entry in copies.items():
        assert tuple(int(part) for part in entry["version"].split(".")) >= (1, 21, 0), path
        assert entry.get("dev") is True, f"{path} ships now, so it needs a license review"


def test_the_shipped_filelock_has_its_december_lock_fixes_and_a_review():
    """filelock before 4.3.0 has 30 advisories published 4 December 2026 (CVE-2026-144333 to
    CVE-2026-144405), several of them another local account turning a lock into a write or
    delete of the owner's files. It ships with the backend through fastembed's
    huggingface-hub, which takes its download locks with it."""
    import tomllib

    locked = [
        package["version"]
        for package in tomllib.loads((ROOT / "uv.lock").read_text())["package"]
        if package["name"] == "filelock"
    ]
    assert len(locked) == 1
    assert tuple(int(part) for part in locked[0].split(".")) >= (4, 3, 0)
    reviews = json.loads((ROOT / "packaging/licenses/reviewed.json").read_text())["python"]
    assert reviews.get("filelock", {}).get("version") == locked[0]


def test_the_shipped_pypdf_has_its_size_limits_for_hostile_pdfs_and_a_review():
    """pypdf 7.2.0 (26 November 2026) caps memory for embedded-file dictionaries and indexed
    color-space lookup tables, and validates cmap sizes before splitting them. Rem and the
    Second Brain read PDFs that a web page, an attachment or an agent can supply."""
    import tomllib

    locked = [
        package["version"]
        for package in tomllib.loads((ROOT / "uv.lock").read_text())["package"]
        if package["name"] == "pypdf"
    ]
    assert len(locked) == 1
    assert tuple(int(part) for part in locked[0].split(".")) >= (7, 2, 0)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert "pypdf>=7.2.0" in project["dependencies"]
    reviews = json.loads((ROOT / "packaging/licenses/reviewed.json").read_text())["python"]
    assert reviews.get("pypdf", {}).get("version") == locked[0]


def test_the_phones_geckoview_carries_firefox_162_0_1s_security_fix():
    """Firefox 162 (MFSA 2026-136, 8 December 2026) fixes 61 high-rated engine bugs,
    including sandbox escapes, and Firefox 162.0.1 (MFSA 2026-142, 15 December 2026) one
    more high-rated layout bug, CVE-2026-151049. The phone's built-in browser opens pages
    from anywhere on GeckoView, so it must ship that build or newer.
    162.0.20261214154921 is the Maven release build with the same build ID as Firefox
    162.0.1 build1."""
    import tomllib

    catalog = tomllib.loads((ROOT / "mobile/android/gradle/libs.versions.toml").read_text())
    version = catalog["versions"]["geckoview"]
    major, minor, build = version.split(".")
    assert (int(major), int(minor), int(build)) >= (162, 0, 20261214154921), version


def test_bundle_includes_packages_only_the_pairing_extra_needs(license_build):
    # The backend binary is built with the devices extra, so its packages ship and need notices.
    root, distributions, output = license_build
    location = root / "paired"
    location.mkdir()
    (location / "LICENSE").write_text("paired license")
    distributions["paired"] = SimpleNamespace(
        metadata={"Name": "paired", "License-Expression": "Apache-2.0"},
        version="1",
        files=[Path("LICENSE")],
        requires=[],
        locate_file=lambda file: location / file,
    )
    distributions["raticode"].requires = ["example", 'paired; extra == "devices"']
    lock = root / "uv.lock"
    lock.write_text(lock.read_text() + '\n[[package]]\nname = "paired"\nversion = "1"')
    reviewed = root / "packaging/licenses/reviewed.json"
    policy = json.loads(reviewed.read_text())
    policy["python"]["paired"] = {"version": "1", "license": "Apache-2.0"}
    reviewed.write_text(json.dumps(policy))
    collector.collect(output)
    inventory = json.loads((output / "inventory.json").read_text())
    assert ("paired", "1") in {(row["name"], row["version"]) for row in inventory}
    assert (output / "python/paired-1/0-LICENSE").read_text() == "paired license"


def test_bundled_extras_match_the_backend_build():
    builds = [ROOT / "scripts/build-backend-binary.cjs", ROOT / "scripts/build-backend-binary.sh"]
    for build in builds:
        text = build.read_text(encoding="utf-8")
        extras = set(re.findall(r"""--extra["']?,?\s*["']?([a-z]+)""", text))
        assert extras == collector.BUNDLED_EXTRAS, build.name
