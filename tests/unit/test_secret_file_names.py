"""The key and credential file names Rem never sends or uploads, shared with Electron.

frontend/electron/secret-files.cjs keeps a copy of agent_credentials' KEY_MATERIAL_NAME
and rem_home's SECRET_IN_FOLDER for Rem's browser uploads;
frontend/electron/tests/secret-files.test.cjs checks the same fixture against it, so the
two copies can't drift apart.
"""

import json
from pathlib import Path

from gofer.ui.rem_home import SECRET_IN_FOLDER, secret_file

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "secret-file-names.json"


def _secret(name: str) -> bool:
    path = Path("/project") / name
    return secret_file(path) or (path.parent.name, path.name) in SECRET_IN_FOLDER


def test_secret_file_names_match_rem_home() -> None:
    names = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert names["match"] and names["no_match"]
    assert [name for name in names["match"] if not _secret(name)] == []
    assert [name for name in names["no_match"] if _secret(name)] == []
