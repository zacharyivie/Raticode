"""Find a Node on PATH that can import the website's TypeScript modules.

Node strips TypeScript types from imported ``.ts`` files from 22.18 on. Tests that run
the website's data modules skip without one, and the skip reason names the Node they
found and its version, so a skip under an old nvm default is plain to see.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

NEEDS = "needs Node 22.18 or newer, which runs TypeScript"


@dataclass(frozen=True)
class TypeScriptNode:
    """The Node to run, or None with the reason a test that needs it skips."""

    path: str | None
    skip_reason: str

    @property
    def needed(self) -> pytest.MarkDecorator:
        return pytest.mark.skipif(self.path is None, reason=self.skip_reason)


def typescript_node(module: Path) -> TypeScriptNode:
    """``node`` from PATH when it imports ``module``, a ``.ts`` file."""
    node = shutil.which("node")
    if node is None:
        return TypeScriptNode(None, f"{NEEDS}; found no node on PATH")
    probe = subprocess.run(
        [node, "--input-type=module", "-e", f"await import({json.dumps(module.as_uri())})"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode == 0:
        return TypeScriptNode(node, "")
    return TypeScriptNode(None, f"{NEEDS}; {node} is {_version(node)}")


def _version(node: str) -> str:
    try:
        done = subprocess.run(
            [node, "--version"], capture_output=True, text=True, check=False, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return "a version it couldn't report"
    return done.stdout.strip() or "a version it couldn't report"
