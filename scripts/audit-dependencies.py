"""Audit the complete lockfiles, including Electron and every Python platform branch.

It also runs the engine check (``scripts/engine_releases.py``): GeckoView and Electron
must not miss a security release that shipped more than a day ago.

An advisory with no fixed release can be allowed in ``python-audit-exceptions.json``.
Each exception names one advisory, one package and one exact version, carries a
reason and an expiry date. Any other advisory or an expired exception fails."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import tomllib
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _load_engine_releases() -> ModuleType:
    path = Path(__file__).resolve().with_name("engine_releases.py")
    spec = importlib.util.spec_from_file_location("engine_releases", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


engine_releases = _load_engine_releases()

EXCEPTIONS_FILE = "python-audit-exceptions.json"


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def load_exceptions() -> list[dict[str, Any]]:
    path = ROOT / EXCEPTIONS_FILE
    if not path.exists():
        return []
    exceptions: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf8"))["exceptions"]
    return exceptions


def unexcused(
    dependencies: list[dict[str, Any]], exceptions: list[dict[str, Any]], day: date
) -> list[str]:
    """Return a failure for every advisory no current exception covers.

    An exception matches the advisory's ID or any of its aliases, for the exact
    package version it names, so a relock to another version needs a new review. It covers
    only an advisory with no fixed release: once a fix ships, the advisory fails until the
    lockfile moves to it. An exception without a reason, or listed twice, fails too, so a
    second copy can't outlive the first one's expiry."""
    allowed: dict[tuple[str, str, str], dict[str, Any]] = {}
    failures = []
    for item in exceptions:
        key = (item["advisory"], _normalize(item["package"]), item["version"])
        if key in allowed:
            failures.append(f"The exception for {key[0]} in {key[1]} {key[2]} is listed twice.")
        if not str(item.get("reason") or "").strip():
            failures.append(f"The exception for {key[0]} in {key[1]} {key[2]} gives no reason.")
        allowed.setdefault(key, item)
    used: set[tuple[str, str, str]] = set()
    for dependency in dependencies:
        package = _normalize(dependency["name"])
        version = dependency["version"]
        for vuln in dependency["vulns"]:
            names = [vuln["id"], *vuln.get("aliases", [])]
            key = next((k for k in ((n, package, version) for n in names) if k in allowed), None)
            if key is None:
                failures.append(f"{vuln['id']} in {package} {version} has no reviewed exception.")
                continue
            used.add(key)
            fixes = [str(fix) for fix in vuln.get("fix_versions") or []]
            if fixes:
                failures.append(
                    f"{key[0]} in {package} {version} is fixed in {', '.join(fixes)}: "
                    "relock to the fix instead of keeping its exception."
                )
            expires = allowed[key]["expires"]
            if date.fromisoformat(expires) < day:
                failures.append(
                    f"The exception for {key[0]} in {package} {version} expired on {expires}."
                )
    for key in allowed:
        if key not in used:
            print(
                f"The exception for {key[0]} in {key[1]} {key[2]} is no longer needed; remove it."
            )
    return failures


def today() -> date:
    return datetime.now(UTC).date()


def audit_packages(packages: list[str], evidence: Path) -> int:
    # pip-audit rejects multiple versions of one project in a requirements file.
    # Split only those collisions, without resolving away any platform branch.
    batches: list[dict[str, str]] = [{}]
    for requirement in packages:
        name = re.sub(r"[-_.]+", "-", requirement.split("==")[0]).lower()
        for batch in batches:
            if name not in batch:
                batch[name] = requirement
                break
        else:
            batches.append({name: requirement})

    output = evidence / "python-audit.json"
    output.unlink(missing_ok=True)
    dependencies: list[dict[str, Any]] = []
    failed = False
    with tempfile.TemporaryDirectory(prefix="python-audit-", dir=evidence) as temporary:
        for index, batch in enumerate(batches):
            inventory = Path(temporary) / f"requirements-{index}.txt"
            inventory.write_text("\n".join(batch.values()) + "\n", encoding="utf8")
            report = Path(temporary) / f"audit-{index}.json"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip_audit",
                    "--disable-pip",
                    "--no-deps",
                    "--progress-spinner",
                    "off",
                    "--format",
                    "json",
                    "--output",
                    str(report),
                    "--requirement",
                    str(inventory),
                ],
                cwd=ROOT,
                check=False,
            )
            # A tool/network failure must not leave a previous clean report behind.
            try:
                payload = json.loads(report.read_text(encoding="utf8"))
                audited = payload["dependencies"]
                actual = {f"{item['name']}=={item['version']}" for item in audited}
                complete = actual == set(batch.values()) and all(
                    "skip_reason" not in item and isinstance(item.get("vulns"), list)
                    for item in audited
                )
            except (OSError, ValueError, KeyError, TypeError):
                complete = False
            if not complete:
                print(
                    "Python dependency audit did not cover the complete inventory.", file=sys.stderr
                )
                return 1
            dependencies.extend(audited)
            # pip-audit exits 1 when it finds advisories; those are judged below.
            found = any(item["vulns"] for item in audited)
            failed = failed or (result.returncode != 0 and not found)

    problems = unexcused(dependencies, load_exceptions(), today())
    for problem in problems:
        print(f"Python dependency audit: {problem}", file=sys.stderr)
    failed = failed or bool(problems)

    output.write_text(
        json.dumps({"dependencies": dependencies, "fixes": []}, indent=2) + "\n",
        encoding="utf8",
    )
    return int(failed)


def main() -> int:
    evidence = ROOT / "audit-evidence"
    evidence.mkdir(exist_ok=True)
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf8"))
    packages = sorted(
        {
            f"{package['name']}=={package['version']}"
            for package in lock["package"]
            if "registry" in package.get("source", {})
        }
    )
    # Keep all platform branches. Resolving this file would drop packages shipped
    # on a different OS, so pip-audit must inspect the exact inventory instead.
    inventory = evidence / "python-lock-inventory.txt"
    inventory.write_text("\n".join(packages) + "\n", encoding="utf8")
    result = audit_packages(packages, evidence)
    npm_lock = json.loads((ROOT / "frontend/package-lock.json").read_text(encoding="utf8"))
    (evidence / "npm-lock-inventory.json").write_text(
        json.dumps(
            {
                "lockfileVersion": npm_lock["lockfileVersion"],
                "packages": {
                    path: {
                        key: package[key]
                        for key in ("version", "integrity", "dev")
                        if key in package
                    }
                    for path, package in npm_lock["packages"].items()
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf8",
    )
    # An engine that misses a security release, or a release feed that can't be
    # read, fails the audit just as an advisory or a failed pip-audit run does.
    engine_problems = engine_releases.check(ROOT)
    for problem in engine_problems:
        print(f"Engine check: {problem}", file=sys.stderr)
    return int(bool(result or engine_problems))


if __name__ == "__main__":
    raise SystemExit(main())
