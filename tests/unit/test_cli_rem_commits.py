"""``Raticode rem commits list`` and ``landing``, end to end against a real local backend.

The backend comes from test_cli_rem_api's fixture. Rem's commit records are stubbed on the
service, so each test sees exactly what the CLI asked for and controls what it gets back.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.unit.test_cli_rem_api import backend as backend
from tests.unit.test_cli_rem_api import cli


def owners_stub(service: Any, monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]) -> list[str]:
    asked: list[str] = []

    def commit_owners(project: str) -> dict[str, Any]:
        asked.append(project)
        return answer

    monkeypatch.setattr(service, "commit_owners", commit_owners)
    return asked


def landing_stub(
    service: Any, monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]
) -> list[dict[str, Any]]:
    asked: list[dict[str, Any]] = []

    def commit_landing(**options: Any) -> dict[str, Any]:
        asked.append(options)
        return answer

    monkeypatch.setattr(service, "commit_landing", commit_landing)
    return asked


def test_rem_commits_list_names_each_commits_rem_and_falls_back_to_its_id(
    backend, monkeypatch, tmp_path
):
    service, project, sent = backend
    first = "a" * 40
    second = "b1234567890c" + "d" * 28
    answer = {
        "repository": str(project),
        "commits": {first: "rem-1", second: "rem-gone"},
        "rems": [{"id": "rem-1", "name": "Scout", "picture": "rat-1"}],
    }
    asked = owners_stub(service, monkeypatch, answer)
    # A relative path with a ".." step reaches the backend as the resolved folder.
    monkeypatch.chdir(tmp_path)
    shown = cli("rem", "commits", "list", "project/../project", "--output", "text")
    assert asked == [str(project.resolve())]
    assert ("GET", "/rem/commits") in sent
    assert shown.stdout.splitlines() == [f"{'a' * 12} Scout", "b1234567890c rem-gone"]
    envelope = cli("rem", "commits", "list", str(project))
    assert envelope["command"] == "rem commits list"
    assert envelope["data"] == answer


def test_rem_commits_list_says_when_nothing_is_recorded(backend, monkeypatch):
    service, project, _ = backend
    owners_stub(service, monkeypatch, {"repository": str(project), "commits": {}, "rems": []})
    shown = cli("rem", "commits", "list", str(project), "--output", "text")
    assert shown.stdout.strip() == "No recorded commits."
    # A backend that leaves both fields out says the same.
    owners_stub(service, monkeypatch, {"repository": str(project)})
    shown = cli("rem", "commits", "list", str(project), "--output", "text")
    assert shown.stdout.strip() == "No recorded commits."


def test_rem_commits_landing_sends_only_the_options_given(backend, monkeypatch, tmp_path):
    service, project, sent = backend
    answer = {"since": "2026-12-04", "until": "2026-12-11", "rems": []}
    asked = landing_stub(service, monkeypatch, answer)
    envelope = cli("rem", "commits", "landing")
    assert envelope["command"] == "rem commits landing" and envelope["data"] == answer
    assert ("GET", "/rem/commits/landing") in sent
    unset = {"since": None, "until": None, "project": None, "branch": None}
    assert asked[-1] == unset
    cli("rem", "commits", "landing", "--branch", "dev")
    assert asked[-1] == {**unset, "branch": "dev"}
    monkeypatch.chdir(tmp_path)
    cli(
        "rem",
        "commits",
        "landing",
        "--since",
        "2026-12-01",
        "--until",
        "2026-12-07",
        "--project",
        "project/../project",
        "--branch",
        "main",
    )
    assert asked[-1] == {
        "since": "2026-12-01",
        "until": "2026-12-07",
        "project": str(project.resolve()),
        "branch": "main",
    }
    # An empty option counts as not given.
    cli("rem", "commits", "landing", "--since", "", "--branch", "")
    assert asked[-1] == unset


def test_rem_commits_landing_prints_each_rems_rate_or_no_commits(backend, monkeypatch):
    service, _, _ = backend
    landing_stub(
        service,
        monkeypatch,
        {
            "since": "2026-12-04",
            "until": "2026-12-11",
            "rems": [
                {"id": "rem-1", "name": "Scout", "commits": 3, "landed": 2, "landing_rate": 2 / 3},
                {"id": "rem-2", "name": "Rem", "commits": 4, "landed": 4, "landing_rate": 1.0},
                {"id": "rem-3", "name": "Quiet", "commits": 0, "landed": 0, "landing_rate": None},
            ],
        },
    )
    shown = cli("rem", "commits", "landing", "--output", "text")
    assert shown.stdout.splitlines() == [
        "2026-12-04 to 2026-12-11",
        "Scout: 2 of 3 (67% landed)",
        "Rem: 4 of 4 (100% landed)",
        "Quiet: 0 of 0 (no commits)",
    ]
