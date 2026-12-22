"""The shared probe for a Node that runs the website's TypeScript modules."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers.node import typescript_node


def _fake_node(folder: Path, *, imports: bool) -> Path:
    folder.mkdir()
    node = folder / "node"
    node.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = --version ]; then echo v20.20.0; exit 0; fi\n'
        f"exit {0 if imports else 1}\n"
    )
    node.chmod(0o755)
    return node


def test_the_skip_reason_names_the_node_found_and_its_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _fake_node(tmp_path / "old", imports=False)
    monkeypatch.setenv("PATH", str(node.parent))

    found = typescript_node(tmp_path / "site.ts")

    assert found.path is None
    assert found.skip_reason == (
        f"needs Node 22.18 or newer, which runs TypeScript; {node} is v20.20.0"
    )


def test_a_node_that_imports_the_module_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _fake_node(tmp_path / "new", imports=True)
    monkeypatch.setenv("PATH", str(node.parent))

    assert typescript_node(tmp_path / "site.ts").path == str(node)


def test_no_node_on_path_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    found = typescript_node(tmp_path / "site.ts")

    assert found.path is None
    assert found.skip_reason.endswith("; found no node on PATH")
