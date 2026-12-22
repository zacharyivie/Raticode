"""Which provider addresses count as local, and Second Brain privacy failing closed.

A brain with Allow cloud processing off reaches only providers on localhost, so the
address check must not mistake a lookalike for localhost. A library that can't be read
stops the turn rather than guessing which brains are private, and records the library
doesn't know never break an agent token's read.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gofer.core.provider_profiles import ResolvedProviderSettings
from gofer.rattish.agent_sandbox import SandboxError, private_brains_to_hide
from gofer.ui.brain_library import BrainLibrary
from gofer.ui.brain_privacy import (
    PrivateBrainError,
    agent_brain_refusal,
    agent_brain_result,
    agent_left_out_refusal,
    agent_snapshot,
    local_profile,
    memory_folder,
    registered_brains,
)
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture

JUNK = b"this file is not an SQLite database\n" * 64


def settings(subscription: str, api_base_url: str | None) -> ResolvedProviderSettings:
    return ResolvedProviderSettings.model_validate(
        {"subscription": subscription, "api_base_url": api_base_url}
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434/v1",
        "http://LOCALHOST/v1",
        "http://127.0.0.1:8080",
        "http://127.8.9.1",
        "http://[::1]:1234",
    ],
)
@pytest.mark.parametrize("subscription", ["openai_api", "anthropic_api"])
def test_a_loopback_address_is_local(subscription: str, url: str) -> None:
    assert local_profile(settings(subscription, url)) is True


@pytest.mark.parametrize(
    "url",
    [
        # Credentials in the address could send them, and the request, somewhere else.
        "http://user:pw@localhost/v1",
        "http://localhost.evil.test/v1",
        # Shorthand IPv4 that some resolvers expand to 127.0.0.1.
        "http://127.1/",
        # Every interface, not the loopback one.
        "http://0.0.0.0:8080",
        "ftp://localhost/",
        # A backslash some parsers read as a path separator, leaving evil.test the host.
        "http://evil.test\\@localhost/",
        "https://api.openai.com/v1",
        None,
    ],
)
def test_anything_else_is_not_local(url: str | None) -> None:
    assert local_profile(settings("openai_api", url)) is False


def test_a_cli_subscription_is_never_local_even_at_localhost() -> None:
    assert local_profile(settings("codex", "http://localhost:11434/v1")) is False


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


def test_a_damaged_library_stops_the_turn(data_dir: Path, tmp_path: Path) -> None:
    library = data_dir / "second-brains" / "library.sqlite3"
    library.parent.mkdir()
    library.write_bytes(JUNK)

    with pytest.raises(PrivateBrainError, match="couldn't read the Second Brain library"):
        registered_brains(data_dir)

    project = tmp_path / "project"
    project.mkdir()
    with pytest.raises(SandboxError) as caught:
        private_brains_to_hide(
            settings("claude_code", None),
            working_dir=project,
            extra_paths=[],
            data_dir=data_dir,
        )
    assert caught.value.code == "RATTISH_SANDBOX_PRIVATE_BRAIN"
    assert "couldn't read the Second Brain library" in caught.value.message
    # Nothing rewrote the damaged file on the way.
    assert library.read_bytes() == JUNK


def test_a_damaged_rem_store_means_no_memory_folder(data_dir: Path) -> None:
    (data_dir / "rem-home.sqlite3").write_bytes(JUNK)
    assert memory_folder(data_dir) is None


def register(library: BrainLibrary, root: Path, *, cloud: bool) -> dict[str, Any]:
    root.mkdir(parents=True)
    (root / "note.md").write_text(f"# {root.name}\n\nA note.\n", encoding="utf-8")
    brain = library.open({"root": str(root), "name": root.name})
    body = library.brain(brain["id"])
    body["settings"]["allowCloud"] = cloud
    library.put_brain(body)
    return body


@pytest.fixture
def brains(library: BrainLibrary, tmp_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    public = register(library, tmp_path / "Public", cloud=True)
    private = register(library, tmp_path / "Diary", cloud=False)
    return public, private


def test_a_source_the_library_doesnt_know_is_dropped(library, brains) -> None:
    public, _private = brains
    result = agent_brain_result(
        library,
        "report_sources",
        {"sources": [{"id": "doc-unknown"}, {"id": "doc-public", "brainId": public["id"]}]},
    )
    assert result["sources"] == [{"id": "doc-public", "brainId": public["id"]}]

    passages = agent_brain_result(
        library, "passages", {"documents": [{"id": "doc-unknown"}], "missing": []}
    )
    assert passages == {"documents": [], "missing": ["doc-unknown"]}


def test_an_unknown_brain_is_left_to_the_library(library, brains) -> None:
    public, private = brains
    assert (
        agent_brain_refusal(library, "search", {"brainIds": ["brain-unknown", public["id"]]})
        is None
    )
    # Skipping the unknown brain still checks the ones after it.
    refusal = agent_brain_refusal(library, "search", {"brainIds": ["brain-unknown", private["id"]]})
    assert refusal and "Diary keeps Allow cloud processing off" in refusal


def test_an_unknown_document_is_left_to_the_library(library, brains) -> None:
    assert agent_left_out_refusal(library, "original", {"id": "doc-unknown"}) is None


def test_an_unchanged_snapshot_comes_back_as_is() -> None:
    payload: dict[str, Any] = {
        "unchanged": True,
        "revision": 7,
        "brains": [{"id": "brain-private", "name": "Diary", "settings": {}}],
        "documents": [{"id": "doc-1", "brainId": "brain-private"}],
    }
    assert agent_snapshot(payload) is payload
    assert payload["brains"] == [{"id": "brain-private", "name": "Diary", "settings": {}}]
