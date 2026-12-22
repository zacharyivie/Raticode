"""What the headless module refuses: expired or unsafe agent tokens, bad token and
endpoint files, unsafe new files, bad Rem settings files and a second backend.

The Rem settings tests pin the current project and brain rules, so a later change to
the file (such as adding more brains) keeps them.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import headless

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


def _rewrite_store(store: headless.AgentTokenStore, change: Any) -> None:
    """Edit the store file in place the way a hand edit would, keeping it 0600."""
    document = json.loads(store.path.read_text(encoding="utf-8"))
    change(document)
    headless.write_private_file(store.path, json.dumps(document) + "\n")


# Agent tokens -------------------------------------------------------------------------


def test_an_expired_agent_token_grants_nothing_but_is_still_listed(data_dir: Path) -> None:
    store = headless.AgentTokenStore(data_dir)
    token = store.create("ci", expires_days=1)
    assert store.grant(token) == headless.AgentGrant("ci")

    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()

    def expire(document: dict[str, Any]) -> None:
        document["tokens"][0]["expires_at"] = past

    _rewrite_store(store, expire)

    assert store.grant(token) is None
    assert store.match(token) is None
    listed = store.list()
    assert [item.name for item in listed] == ["ci"]
    assert listed[0].expires_at == past
    assert listed[0].expired()
    assert listed[0].to_payload()["expired"] is True


def test_a_token_expiring_in_the_future_still_grants(data_dir: Path) -> None:
    store = headless.AgentTokenStore(data_dir)
    token = store.create("later", expires_days=30)
    assert store.grant(token) == headless.AgentGrant("later")
    assert not store.list()[0].expired()


@posix_only
def test_a_store_other_accounts_can_read_grants_nothing(data_dir: Path) -> None:
    store = headless.AgentTokenStore(data_dir)
    token = store.create("ci")
    store.path.chmod(0o644)
    assert headless.AgentTokenStore(data_dir).grant(token) is None
    assert store.grant(token) is None


def test_a_store_holding_a_list_grants_nothing(data_dir: Path) -> None:
    store = headless.AgentTokenStore(data_dir)
    token = store.create("ci")
    headless.write_private_file(store.path, "[]")
    assert headless.AgentTokenStore(data_dir).grant(token) is None
    with pytest.raises(headless.HeadlessError, match="malformed"):
        headless.AgentTokenStore(data_dir).list()


def test_a_token_without_the_agent_prefix_grants_nothing(data_dir: Path) -> None:
    store = headless.AgentTokenStore(data_dir)
    token = store.create("ci")
    assert store.grant(token.removeprefix(headless.AGENT_TOKEN_PREFIX)) is None


@pytest.mark.parametrize("days", [0, -1])
def test_create_refuses_expiry_under_one_day(data_dir: Path, days: int) -> None:
    store = headless.AgentTokenStore(data_dir)
    with pytest.raises(headless.HeadlessError, match="--expires-days must be 1 or more"):
        store.create("ci", expires_days=days)
    assert store.list() == []


@pytest.mark.parametrize("name", ["CI", "Deploy", "ci-Bot"])
def test_create_refuses_uppercase_names(data_dir: Path, name: str) -> None:
    store = headless.AgentTokenStore(data_dir)
    with pytest.raises(headless.HeadlessError, match="lowercase"):
        store.create(name)
    assert not store.path.exists()


# Token and endpoint files -------------------------------------------------------------


def _token_file(tmp_path: Path, text: str, mode: int = 0o600) -> Path:
    path = tmp_path / "token"
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def test_read_token_file_refuses_a_short_token(tmp_path: Path) -> None:
    path = _token_file(tmp_path, "x" * 23)
    with pytest.raises(headless.HeadlessError, match="24 or more characters"):
        headless.read_token_file(path)


def test_read_token_file_refuses_a_token_with_whitespace(tmp_path: Path) -> None:
    path = _token_file(tmp_path, "x" * 20 + " " + "y" * 20)
    with pytest.raises(headless.HeadlessError, match="usable token"):
        headless.read_token_file(path)


@posix_only
def test_read_token_file_refuses_a_file_others_can_read(tmp_path: Path) -> None:
    path = _token_file(tmp_path, "x" * 40, mode=0o644)
    with pytest.raises(headless.HeadlessError, match="chmod 600"):
        headless.read_token_file(path)


def test_read_token_file_trims_a_trailing_newline(tmp_path: Path) -> None:
    assert headless.read_token_file(_token_file(tmp_path, "x" * 40 + "\n")) == "x" * 40


@pytest.mark.parametrize("record", [{"pid": 1}, {"url": 8080}, ["http://127.0.0.1"]])
def test_read_endpoint_refuses_a_record_without_a_url(data_dir: Path, record: Any) -> None:
    headless.write_private_file(headless.endpoint_path(data_dir), json.dumps(record))
    with pytest.raises(headless.HeadlessError, match="isn't a Raticode endpoint record"):
        headless.read_endpoint(data_dir)


def test_create_private_file_refuses_an_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "agent.token"
    path.write_text("kept", encoding="utf-8")
    with pytest.raises(headless.HeadlessError, match="already exists"):
        headless.create_private_file(path, "new")
    assert path.read_text(encoding="utf-8") == "kept"


@posix_only
def test_create_private_file_refuses_a_dangling_symlink_without_creating_its_target(
    tmp_path: Path,
) -> None:
    target = tmp_path / "elsewhere" / "stolen.token"
    target.parent.mkdir()
    link = tmp_path / "agent.token"
    link.symlink_to(target)
    with pytest.raises(headless.HeadlessError, match="already exists"):
        headless.create_private_file(link, "secret")
    assert not target.exists()
    assert link.is_symlink()


# Rem settings file --------------------------------------------------------------------


def _settings(tmp_path: Path, payload: Any, mode: int = 0o600) -> Path:
    path = tmp_path / "rem-settings.json"
    text = payload if isinstance(payload, str) else json.dumps(payload)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


@posix_only
@pytest.mark.parametrize("mode", [0o620, 0o602, 0o666])
def test_rem_settings_refuse_a_file_other_accounts_can_change(tmp_path: Path, mode: int) -> None:
    path = _settings(tmp_path, {"projects": []}, mode=mode)
    with pytest.raises(headless.HeadlessError, match="chmod go-w"):
        headless.load_rem_settings(path)


def test_rem_settings_refuse_a_file_over_the_size_cap(tmp_path: Path) -> None:
    text = "{}" + " " * (headless.MAX_REM_SETTINGS_BYTES - 1)
    path = _settings(tmp_path, text)
    cap = headless.MAX_REM_SETTINGS_BYTES
    with pytest.raises(headless.HeadlessError, match=f"larger than {cap} bytes"):
        headless.load_rem_settings(path)
    # One byte less fits.
    path.write_text(text[:-1], encoding="utf-8")
    assert headless.load_rem_settings(path) == {"projects": []}


@pytest.mark.parametrize("text", ["{not json", '{"projects": [}', ""])
def test_rem_settings_refuse_invalid_json(tmp_path: Path, text: str) -> None:
    path = _settings(tmp_path, text)
    with pytest.raises(headless.HeadlessError, match="isn't valid JSON"):
        headless.load_rem_settings(path)


def test_rem_settings_refuse_bytes_that_arent_utf8(tmp_path: Path) -> None:
    path = tmp_path / "rem-settings.json"
    path.write_bytes(b'{"projects": ["\xff"]}')
    path.chmod(0o600)
    with pytest.raises(headless.HeadlessError, match="isn't valid JSON"):
        headless.load_rem_settings(path)


@pytest.mark.parametrize("payload", [[], "projects", 3, None])
def test_rem_settings_refuse_a_file_that_isnt_an_object(tmp_path: Path, payload: Any) -> None:
    with pytest.raises(headless.HeadlessError, match="must hold a JSON object"):
        headless.load_rem_settings(_settings(tmp_path, json.dumps(payload)))


@pytest.mark.parametrize("projects", ["/home", {"root": "/home"}, 1])
def test_rem_settings_refuse_projects_that_isnt_a_list(tmp_path: Path, projects: Any) -> None:
    path = _settings(tmp_path, {"projects": projects})
    with pytest.raises(headless.HeadlessError, match="projects must be a list"):
        headless.load_rem_settings(path)


@pytest.mark.parametrize("project", [5, None, ["/home"], {"name": "x"}, {"root": 5}])
def test_rem_settings_refuse_a_project_that_isnt_a_path(tmp_path: Path, project: Any) -> None:
    path = _settings(tmp_path, {"projects": [project]})
    with pytest.raises(headless.HeadlessError, match="folder path or an object with a root"):
        headless.load_rem_settings(path)


def test_rem_settings_refuse_a_relative_project_folder(tmp_path: Path) -> None:
    (tmp_path / "relative").mkdir()
    path = _settings(tmp_path, {"projects": ["relative"]})
    with pytest.raises(headless.HeadlessError, match="must be an existing absolute path"):
        headless.load_rem_settings(path)


def test_rem_settings_refuse_a_missing_project_folder(tmp_path: Path) -> None:
    missing = tmp_path / "gone"
    path = _settings(tmp_path, {"projects": [{"root": str(missing)}]})
    with pytest.raises(headless.HeadlessError, match="must be an existing absolute path"):
        headless.load_rem_settings(path)


def test_rem_settings_refuse_a_project_that_is_a_file(tmp_path: Path) -> None:
    file = tmp_path / "notes.txt"
    file.write_text("", encoding="utf-8")
    path = _settings(tmp_path, {"projects": [str(file)]})
    with pytest.raises(headless.HeadlessError, match="must be an existing absolute path"):
        headless.load_rem_settings(path)


@pytest.mark.parametrize("brain", ["/brain", [], True, 0])
def test_rem_settings_refuse_a_brain_that_isnt_an_object(tmp_path: Path, brain: Any) -> None:
    path = _settings(tmp_path, {"brain": brain})
    with pytest.raises(headless.HeadlessError, match="brain must be an object"):
        headless.load_rem_settings(path)


@pytest.mark.parametrize("root", [None, "", "brain", "missing"])
def test_rem_settings_refuse_an_enabled_brain_without_an_existing_absolute_root(
    tmp_path: Path, root: str | None
) -> None:
    (tmp_path / "brain").mkdir()
    brain: dict[str, Any] = {"enabled": True}
    if root == "missing":
        brain["root"] = str(tmp_path / "missing")
    elif root is not None:
        brain["root"] = root
    path = _settings(tmp_path, {"brain": brain})
    with pytest.raises(headless.HeadlessError, match="brain.root must be an existing absolute"):
        headless.load_rem_settings(path)


def test_rem_settings_accept_a_disabled_brain_without_a_root(tmp_path: Path) -> None:
    path = _settings(tmp_path, {"brain": {"enabled": False, "grantId": "g"}})
    assert headless.load_rem_settings(path)["brain"] == {"enabled": False}


def test_rem_settings_drop_grants_from_projects_and_brain(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    brain_root = tmp_path / "brain"
    brain_root.mkdir()
    payload = {
        "projects": [
            {"root": str(project / "." / ".." / "project"), "grantId": "grant-1", "x": 1},
            str(project),
        ],
        "brain": {
            "enabled": True,
            "root": str(brain_root),
            "grantId": "grant-2",
            "workspaceGrants": {"a": "grant-3"},
            "cloud": True,
        },
        "other": "kept",
    }
    loaded = headless.load_rem_settings(_settings(tmp_path, payload))
    resolved = str(project.resolve())
    assert loaded["projects"] == [
        {"root": resolved, "x": 1, "name": "project"},
        {"root": resolved, "name": "project"},
    ]
    assert loaded["brain"] == {"enabled": True, "root": str(brain_root.resolve()), "cloud": True}
    assert loaded["other"] == "kept"


def test_rem_settings_keep_a_project_name_given_in_the_file(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    path = _settings(tmp_path, {"projects": [{"root": str(project), "name": "Shop"}]})
    assert headless.load_rem_settings(path)["projects"][0]["name"] == "Shop"


def test_rem_settings_refuse_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(headless.HeadlessError, match="doesn't exist"):
        headless.load_rem_settings(tmp_path / "rem-settings.json")


# The backend lock ---------------------------------------------------------------------


def test_hold_backend_lock_refuses_an_unknown_kind(data_dir: Path) -> None:
    with pytest.raises(ValueError, match="Unknown backend kind 'phone'"):
        headless.hold_backend_lock(data_dir, kind="phone")
    assert not headless.headless_dir(data_dir).exists()


def test_a_second_backend_on_a_held_folder_is_refused_naming_the_holder(data_dir: Path) -> None:
    descriptor = headless.hold_backend_lock(data_dir, kind="headless")
    try:
        with pytest.raises(headless.HeadlessError) as refused:
            headless.hold_backend_lock(data_dir, kind="headless")
        assert headless.backend_lock_holder(data_dir) == "headless"
    finally:
        headless.release_backend_lock(descriptor)
    message = str(refused.value)
    assert f"A headless Raticode backend is already running with the data folder {data_dir}" in (
        message
    )
    assert "--data-dir" in message
    # Once the first backend stops, the folder is free again.
    assert headless.backend_lock_holder(data_dir) is None


def test_a_desktop_holder_is_named_to_a_second_headless_backend(data_dir: Path) -> None:
    descriptor = headless.hold_backend_lock(data_dir, kind="desktop")
    try:
        with pytest.raises(headless.HeadlessError, match="desktop app is using the data folder"):
            headless.hold_backend_lock(data_dir, kind="headless")
    finally:
        headless.release_backend_lock(descriptor)


def test_a_folder_that_cant_be_locked_warns_and_still_returns_a_descriptor(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(headless, "_try_lock", lambda descriptor: None)
    with caplog.at_level(logging.WARNING, logger=headless.__name__):
        descriptor = headless.hold_backend_lock(data_dir, kind="headless")
    try:
        assert isinstance(descriptor, int)
        os.fstat(descriptor)  # still open
        warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert any(f"The data folder {data_dir} can't be locked" in line for line in warnings)
        record = json.loads(headless.backend_record_path(data_dir).read_text(encoding="utf-8"))
        assert record == {"kind": "headless", "pid": os.getpid()}
    finally:
        headless.release_backend_lock(descriptor)
