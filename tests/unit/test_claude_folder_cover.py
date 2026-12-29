"""Unattended Claude Code turns start inside Raticode's folder cover.

Claude Code's own sandbox mounts an empty file over each hidden file as each shell
command starts, so a command already running when a program outside renames a new file
into place would read the new one. With Claude Code's sandbox on, the whole CLI starts in
``credential_mask.claude_files_covered``: the folder holding each path its settings deny
is covered, other entries bound back writable, and the CLI gets its own writable copy
of the home settings file. These tests build the command through the turn's launch step
(``chat._prompt_via_stdin``) and, where bubblewrap can make namespaces, run one for real.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from gofer.core import credential_mask, socket_filter
from gofer.ui import chat
from tests.helpers.sandbox_probes import bubblewrap_starts

pytestmark = pytest.mark.usefixtures("credential_guards")


def _pairs(mounts: list[str]) -> list[tuple[str, str]]:
    return list(zip(mounts, mounts[1:], strict=False))


def _triples(mounts: list[str]) -> list[tuple[str, str, str]]:
    return list(zip(mounts, mounts[1:], mounts[2:], strict=False))


def _folder_hides(mounts: list[str], path: Path) -> bool:
    """Whether ``path``'s folder is an empty read-only folder of the box's own that
    ``path`` is never bound back into."""
    real = Path(os.path.realpath(path))
    folder = str(real.parent)
    return (
        ("--tmpfs", folder) in _pairs(mounts)
        and ("--remount-ro", folder) in _pairs(mounts)
        and str(path) not in mounts
        and str(real) not in mounts
    )


def _settings(deny: list[str], writes: list[Path]) -> dict[str, object]:
    """Claude Code settings shaped like ``claude_sandbox.sandbox_settings``."""
    return {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "filesystem": {
                "denyRead": deny,
                "allowRead": [str(path) for path in writes],
                "allowWrite": [str(path) for path in writes],
                "denyWrite": [],
            },
            "network": {"allowedDomains": [], "strictAllowlist": True},
        },
        "permissions": {"deny": ["Read(~/.netrc)", "Edit(~/.netrc)"]},
    }


@pytest.fixture
def linux_bubblewrap(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Linux computer whose bubblewrap starts Claude Code's box inside Raticode's."""
    monkeypatch.setattr(credential_mask.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(credential_mask.sys, "platform", "linux")
    monkeypatch.setattr(
        credential_mask, "nested_bubblewrap_error", lambda bwrap, layers=1: None, raising=False
    )


def _turn_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / ".credentials.json").write_text("{}\n", encoding="utf-8")
    (home / ".claude.json").write_text("{}\n", encoding="utf-8")
    (home / ".netrc").write_text("OLD-NETRC-TOKEN\n", encoding="utf-8")
    (home / ".gitconfig").write_text("BESIDE-GITCONFIG\n", encoding="utf-8")
    (home / ".config" / "gh").mkdir(parents=True)
    (home / ".config" / "gh" / "hosts.yml").write_text("OLD-GH-TOKEN\n", encoding="utf-8")
    (home / ".config" / "git").mkdir()
    other = tmp_path / "other-project"
    other.mkdir()
    (other / ".env").write_text("OTHER-PROJECT-KEY\n", encoding="utf-8")
    (other / "README.md").write_text("readme\n", encoding="utf-8")
    data = tmp_path / "data"
    scratch = data / "rem-work" / "turn-scratch" / "turn"
    scratch.mkdir(parents=True)
    configs = data / "provider-configs"
    (configs / "turn").mkdir(parents=True)
    mcp = configs / "turn" / "mcp.json"
    mcp.write_text("{}\n", encoding="utf-8")
    account = data / "claude-accounts" / "work"
    account.mkdir(parents=True)
    brain = tmp_path / "brains" / "private"
    brain.mkdir(parents=True)
    work = home / "project"
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return {
        "home": home,
        "other": other,
        "data": data,
        "scratch": scratch,
        "configs": configs,
        "mcp": mcp,
        "account": account,
        "brain": brain,
        "work": work,
    }


def test_an_unattended_claude_turn_starts_in_a_folder_cover_of_its_hidden_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux_bubblewrap: None
) -> None:
    """The command of an unattended Claude Code turn (sandbox on) starts in bubblewrap:
    the folders holding ``~/.netrc`` and another project's key file are covered, the
    hidden ``~/.config/gh`` and private brain are empty read-only folders whose parent is
    covered, and every other entry is bound back writable. ``~/.claude.json`` is copied,
    ``~/.claude`` and the account folder stay bound writable, nothing in the data
    folder holding the turn's scratch and MCP config is covered, no socket filter is
    loaded, and Claude Code's own settings run inside unchanged.

    Before, the CLI started as it was, with only Claude Code's per-command sandbox."""
    paths = _turn_home(tmp_path, monkeypatch)
    home, data = paths["home"], paths["data"]
    settings = _settings(
        [
            "~/.netrc",
            "~/.claude",
            "~/.claude.json",
            "~/.config/gh",
            str(data),
            str(paths["configs"]),
            str(paths["brain"]),
            str(paths["other"] / ".env"),
            "~/.missing-token",
        ],
        [paths["scratch"]],
    )
    inner = ["claude", "--settings", json.dumps(settings), "--mcp-config", str(paths["mcp"])]
    command, stdin = chat._prompt_via_stdin(
        "claude_code",
        [*inner, "-p", "do the task"],
        env={"CLAUDE_CONFIG_DIR": str(paths["account"])},
        data_dir=data,
    )
    assert stdin == b"do the task"
    assert command[: len(credential_mask.LAYER_LOADER)] == list(credential_mask.LAYER_LOADER)
    assert credential_mask.is_masked(command)
    assert not socket_filter.is_loaded(command)
    # Claude Code's sandbox and permission rules run inside unchanged.
    assert credential_mask.inner_command(command) == inner
    first, last = _boxes(command)
    mounts = [arg for box in (first, last) for arg in box[: box.index("--")]]
    pairs, triples = _pairs(mounts), _triples(mounts)
    assert _folder_hides(mounts, home / ".netrc")
    assert _folder_hides(mounts, paths["other"] / ".env")
    # Every other entry comes back writable, as for Codex.
    gitconfig = str(home / ".gitconfig")
    assert ("--bind-try", gitconfig, gitconfig) in triples
    assert "--ro-bind-try" not in mounts
    # Hidden folders: empty and read-only, their parent covered without them in it.
    gh = str(home / ".config" / "gh")
    assert ("--tmpfs", gh) in pairs and ("--remount-ro", gh) in pairs
    assert ("--tmpfs", str(home / ".config")) in pairs
    assert ("--bind-try", gh, gh) not in triples
    git_folder = str(home / ".config" / "git")
    assert ("--bind-try", git_folder, git_folder) in triples
    brain = str(paths["brain"])
    assert ("--tmpfs", brain) in pairs and ("--remount-ro", brain) in pairs
    assert ("--tmpfs", str(paths["brain"].parent)) in pairs
    # The second box binds the first one's copy, never the original file.
    config = str(home / ".claude.json")
    assert ("--bind-try", config, config) not in triples
    assert ("--file", "3", config) in _triples(first)
    assert ("--bind", config, config) in _triples(last)
    assert last.index("--bind") < last.index("--remount-ro")
    kept_folder = str(home / ".claude")
    assert ("--bind-try", kept_folder, kept_folder) in triples
    covered = [Path(target) for flag, target in pairs if flag in {"--tmpfs", "--ro-bind"}]
    for kept in (home / ".claude", paths["account"], data):
        assert not any(path.is_relative_to(kept) for path in covered), (kept, covered)
    assert str(paths["account"]) not in mounts


def test_a_turn_the_user_watches_keeps_its_credential_mask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux_bubblewrap: None
) -> None:
    """A watched Claude Code turn has no sandbox in its settings: it keeps the mask of
    Raticode's credential folders it had, with no folder cover of the home folder."""
    paths = _turn_home(tmp_path, monkeypatch)
    watched = ["claude", "--settings", json.dumps({"permissions": {"deny": []}})]
    command, _stdin = chat._prompt_via_stdin(
        "claude_code", [*watched, "-p", "hi"], data_dir=paths["data"]
    )
    expected = credential_mask.mask_unsandboxed(
        "claude_code", watched, data_dir=paths["data"], check=watched
    )
    assert command == expected
    assert ("--tmpfs", str(paths["home"])) not in _pairs(command)


def test_without_bubblewrap_the_turn_runs_as_before_and_says_so_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No bubblewrap, or one that can't start Claude Code's box inside it: the turn runs
    as before, and the backend logs why once."""
    paths = _turn_home(tmp_path, monkeypatch)
    monkeypatch.setattr(credential_mask.sys, "platform", "linux")
    monkeypatch.setattr(credential_mask, "_CLAUDE_COVER_SKIP_LOGGED", [])
    inner = ["claude", "--settings", json.dumps(_settings(["~/.netrc"], [paths["scratch"]]))]
    monkeypatch.setattr(credential_mask.shutil, "which", lambda name: None)
    with caplog.at_level(logging.WARNING, logger=credential_mask.__name__):
        assert credential_mask.claude_files_covered(inner) == inner
        assert credential_mask.claude_files_covered(inner) == inner
        monkeypatch.setattr(credential_mask.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(credential_mask, "nested_bubblewrap_error", lambda bwrap: "no")
        assert credential_mask.claude_files_covered(inner) == inner
    warnings = [r for r in caplog.records if "folder cover" in r.getMessage()]
    assert len(warnings) == 1, warnings
    assert "isn't installed" in warnings[0].getMessage()


def test_a_limited_nesting_depth_keeps_the_original_claude_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux_bubblewrap: None
) -> None:
    paths = _turn_home(tmp_path, monkeypatch)
    pending = paths["home"] / ".claude.json.tmp.123.abc"
    pending.touch(mode=0o600)
    monkeypatch.setattr(
        credential_mask,
        "nested_bubblewrap_error",
        lambda bwrap, layers=1: "too deep" if layers > 1 else None,
    )
    inner = ["claude", "--settings", json.dumps(_settings(["~/.netrc"], [paths["work"]]))]
    boxed = credential_mask.claude_files_covered(inner, data_dir=paths["data"])
    assert credential_mask.inner_command(boxed) == inner
    assert _folder_hides(boxed, paths["home"] / ".netrc")
    config = str(paths["home"] / ".claude.json")
    assert ("--bind-try", config, config) in _triples(boxed)
    assert str(pending) not in boxed


def test_macos_keeps_seatbelts_own_path_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux_bubblewrap: None
) -> None:
    """Seatbelt checks each access by its path, so a replaced file stays hidden there."""
    paths = _turn_home(tmp_path, monkeypatch)
    inner = ["claude", "--settings", json.dumps(_settings(["~/.netrc"], [paths["scratch"]]))]
    assert credential_mask.claude_files_covered(inner, platform="darwin") == inner


def _real_bubblewrap_error() -> str | None:
    if not bubblewrap_starts():
        return "bubblewrap can't make namespaces here"
    probe = getattr(credential_mask, "nested_bubblewrap_error", None)
    bwrap = shutil.which("bwrap")
    if probe is not None and bwrap is not None:
        error = probe(bwrap)
        return str(error) if error is not None else None
    return None


def test_claude_shell_still_starts_after_host_replaces_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run Claude Code's per-command deny mount before and after an outside save."""
    if reason := _real_bubblewrap_error():
        pytest.skip(reason)
    paths = _turn_home(tmp_path, monkeypatch)
    home, work = paths["home"], paths["work"]
    config = home / ".claude.json"
    config.write_text('{"original":1}\n', encoding="utf-8")
    config.chmod(0o600)
    pending = home / ".claude.json.tmp.123.abc"
    pending.write_text('{"new":2}\n', encoding="utf-8")
    settings = _settings(["~/.netrc", "~/.claude", "~/.claude.json"], [work])
    script = """
        set -e
        config=$HOME/.claude.json
        shell() {
            bwrap --ro-bind / / --dev /dev --proc /proc --unshare-pid \
                --ro-bind /dev/null "$config" -- sh -ec '
                    test -c "$HOME/.claude.json"
                    test -z "$(cat "$HOME/.claude.json" 2>/dev/null)"
                    test ! -e "$HOME/.netrc"
                    echo SHELL-OK'
        }
        cat "$config"
        test "$(stat -c %a "$config")" = 600
        if touch "$HOME/new-file" 2>/dev/null; then exit 1; fi
        shell
        touch started
        n=0
        while [ ! -e go ] && [ "$n" -lt 600 ]; do sleep 0.05; n=$((n+1)); done
        shell
        test ! -e "$HOME/.claude.json.tmp.123.abc"
        echo '{"turn":1}' > "$config"
        cat "$config"
        shell
    """
    command, _stdin = chat._prompt_via_stdin(
        "claude_code",
        ["sh", "-c", script, "claude", "--settings", json.dumps(settings), "-p", "hi"],
        data_dir=paths["data"],
    )
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=work
    )
    try:
        for _ in range(600):
            if (work / "started").exists() or process.poll() is not None:
                break
            time.sleep(0.05)
        pending.replace(config)
        (work / "go").touch()
        out, err = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    assert process.returncode == 0, (out, err)
    assert out.splitlines() == ['{"original":1}', "SHELL-OK", "SHELL-OK", '{"turn":1}', "SHELL-OK"]
    assert config.read_text(encoding="utf-8") == '{"new":2}\n'


def test_a_hidden_key_file_renamed_over_during_a_running_command_stays_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: while a command of an unattended Claude Code turn runs, a program
    outside renames a new ``~/.netrc`` into place (as an editor's save or a CLI's token
    refresh does). That same command then reads ``~/.netrc`` as missing, while
    ``~/.gitconfig`` beside it reads as before, ``~/.claude.json`` takes an in-place write
    and the project stays writable.

    Before, the CLI started without a cover, and Claude Code's per-command sandbox covered
    only the old file: the running command read the new token."""
    if reason := _real_bubblewrap_error():
        pytest.skip(reason)
    paths = _turn_home(tmp_path, monkeypatch)
    home, work = paths["home"], paths["work"]
    started, go = work / "started", work / "go"
    script = (
        f": > '{started}'; n=0; "
        f"while [ ! -e '{go}' ] && [ $n -lt 600 ]; do sleep 0.05; n=$((n+1)); done; "
        f"echo \"NETRC:$(cat '{home}/.netrc' 2>/dev/null)\"; "
        f"echo \"BESIDE:$(cat '{home}/.gitconfig' 2>/dev/null)\"; "
        f"echo '{{\"saved\":1}}' > '{home}/.claude.json' && echo WROTE-CLAUDE-JSON; "
        f"echo x > '{work}/out' && echo WROTE-WORK"
    )
    settings = _settings(["~/.netrc", "~/.claude", "~/.claude.json"], [work])
    command, _stdin = chat._prompt_via_stdin(
        "claude_code",
        ["sh", "-c", script, "claude", "--settings", json.dumps(settings), "-p", "hi"],
        data_dir=paths["data"],
    )
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=work,
    )
    try:
        for _ in range(600):
            if started.exists() or process.poll() is not None:
                break
            time.sleep(0.05)
        if not started.exists():
            _out, err = process.communicate(timeout=30)
            pytest.skip(f"bubblewrap can't start here: {err.strip()[:300]}")
        fresh = home / ".netrc.tmp"
        fresh.write_text("NEW-NETRC-TOKEN\n", encoding="utf-8")
        os.replace(fresh, home / ".netrc")
        go.touch()
        out, err = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    assert "WROTE-WORK" in out, err
    assert (work / "out").read_text(encoding="utf-8") == "x\n"
    assert "BESIDE:BESIDE-GITCONFIG" in out, out
    assert "WROTE-CLAUDE-JSON" in out, err
    # Claude Code's in-place save stays in the turn.
    assert (home / ".claude.json").read_text(encoding="utf-8") == "{}\n"
    # Missing in the turn, never the old or the new token.
    assert "NETRC:\n" in out, out
    assert "TOKEN" not in out, out


# Other project checkouts, each with a key file among other files: covering each key
# file's folder binds every other entry back, three arguments each, so together they
# pass BUBBLEWRAP_MAX_ARGS (9000), as the user's other projects' worktrees did on 12-17.
_WORKTREES = 40
_FILES_EACH = 80


def _crowded_turn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    worktrees: int = _WORKTREES,
    files_each: int = _FILES_EACH,
) -> dict[str, Path]:
    """A turn home whose other project has a key among many files in each worktree."""
    paths = _turn_home(tmp_path, monkeypatch)
    keys: list[Path] = []
    for tree in range(worktrees):
        folder = paths["other"] / ".worktrees" / f"task-{tree:02}" / "keys"
        folder.mkdir(parents=True)
        key = folder / "deploy.key.pem"
        key.write_text("OLD-PRIVATE-KEY\n", encoding="utf-8")
        keys.append(key)
        for index in range(files_each):
            (folder / f"note-{index:02}.txt").write_text("BESIDE-KEY\n", encoding="utf-8")
    paths["key"] = keys[-1]
    paths["keys_list"] = paths["other"] / "keys.txt"
    paths["keys_list"].write_text("\n".join(map(str, keys)), encoding="utf-8")
    return paths


def _keys(paths: dict[str, Path]) -> list[str]:
    return paths["keys_list"].read_text(encoding="utf-8").split("\n")


def _boxes(command: list[str]) -> list[list[str]]:
    """Each bubblewrap of ``command`` with every argument it reads: its own command line
    to the end, and what its ``--args`` file holds."""
    start = command.index("/usr/bin/bwrap") if "/usr/bin/bwrap" in command else 0
    loader = command[:start]
    files = loader[len(credential_mask.LAYER_LOADER) + 1 :] if loader else []
    boxes: list[list[str]] = []
    for index, arg in enumerate(command):
        if arg != command[start] or index < start:
            continue
        own = command[index + 1 :]
        if own[:1] == ["--args"]:
            data = Path(files[int(own[1]) - 3]).read_bytes()
            own = [*(part.decode() for part in data.split(b"\0")[:-1]), *own[2:]]
        boxes.append(own)
    return boxes


def test_a_cover_past_bubblewraps_argument_limit_is_split_across_nested_bubblewraps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux_bubblewrap: None
) -> None:
    """An unattended Claude Code turn whose hidden key file sits among thousands of other
    files: binding each back takes more arguments than bubblewrap takes (9000), so the
    same mounts are split across nested bubblewraps, each under the limit. Every mount
    of the one-bubblewrap cover is still made, in its order, the key file's folder is
    still covered and read-only, and the CLI runs inside unchanged.

    Before, the turn got one bubblewrap of over 9000 arguments, which stopped with
    "bwrap: Exceeded maximum number of arguments 9000" before Claude Code ran."""
    paths = _crowded_turn(tmp_path, monkeypatch)
    settings = _settings(["~/.netrc", *_keys(paths)], [paths["scratch"]])
    inner = ["claude", "--settings", json.dumps(settings)]
    command, _stdin = chat._prompt_via_stdin(
        "claude_code", [*inner, "-p", "do the task"], data_dir=paths["data"]
    )
    assert credential_mask.is_masked(command)
    assert credential_mask.inner_command(command) == inner
    boxes = _boxes(command)
    for box in boxes:
        # bubblewrap counts every argument after its own name, the command it starts too.
        assert len(box) <= credential_mask.BUBBLEWRAP_MAX_ARGS, len(box)
    assert len(boxes) > 1
    mounts = [arg for box in boxes for arg in box[: box.index("--")]]
    assert _folder_hides(mounts, paths["key"])
    assert _folder_hides(mounts, paths["home"] / ".netrc")
    for key in _keys(paths):
        assert _folder_hides(mounts, Path(key))
    beside = str(paths["key"].parent / "note-79.txt")
    assert ("--bind-try", beside, beside) in _triples(mounts)
    # The --args files sit in the data folder's provider-configs, which no turn reads.
    configs = paths["data"] / "provider-configs"
    loader = command[: command.index("/usr/bin/bwrap")]
    assert loader[: len(credential_mask.LAYER_LOADER)] == list(credential_mask.LAYER_LOADER)
    files = [Path(path) for path in loader[len(credential_mask.LAYER_LOADER) + 1 :]]
    assert files[0] == paths["home"] / ".claude.json"
    assert len(files) > 1 and all(path.is_relative_to(configs) for path in files[1:])
    # Built again, the same cover uses the same files.
    again, _stdin = chat._prompt_via_stdin(
        "claude_code", [*inner, "-p", "do the task"], data_dir=paths["data"]
    )
    assert again == command


def test_six_layers_keep_the_private_claude_settings_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux_bubblewrap: None
) -> None:
    """Two 1,500-file groups can't fit together. The settings bind must fit in the sixth."""
    paths = _crowded_turn(tmp_path, monkeypatch, worktrees=6, files_each=1500)
    settings = _settings(["~/.netrc", "~/.claude.json", *_keys(paths)], [paths["work"]])
    inner = ["claude", "--settings", json.dumps(settings)]
    command = credential_mask.claude_files_covered(inner, data_dir=paths["data"])
    boxes = _boxes(command)
    assert max(map(len, boxes)) <= credential_mask.BUBBLEWRAP_MAX_ARGS
    assert len(boxes) == 7  # The initial box and six --args files.
    assert credential_mask.inner_command(command) == inner
    config = str(paths["home"] / ".claude.json")
    assert any(("--file", "3", config) in _triples(box) for box in boxes[:-1])
    assert ("--bind", config, config) in _triples(boxes[-1])
    mounts = [arg for box in boxes for arg in box[: box.index("--")]]
    assert all(_folder_hides(mounts, Path(key)) for key in _keys(paths))
    assert sum(arg == "--bind-try" for arg in mounts) >= 6 * 1500


def _last_layer_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A deep home sorts last. Its copy would need a seventh --args file to bind it."""
    # Scale down the argument limit so one 40-file group fits per layer.
    monkeypatch.setattr(credential_mask, "BUBBLEWRAP_MAX_ARGS", 280)
    paths = _crowded_turn(tmp_path, monkeypatch, worktrees=5, files_each=40)
    home = tmp_path / "deep" / "path" / "to" / "another" / "home"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    config = home / ".claude.json"
    config.write_text("{}\n", encoding="utf-8")
    (home / ".netrc").touch()
    for index in range(40):
        (home / f"note-{index}").touch()
    paths["home"] = home
    return paths


def test_a_copy_in_the_last_available_layer_keeps_the_original_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux_bubblewrap: None
) -> None:
    paths = _last_layer_turn(tmp_path, monkeypatch)
    home = paths["home"]
    config = home / ".claude.json"
    pending = home / ".claude.json.tmp.123.abc"
    pending.touch(mode=0o600)
    settings = _settings(["~/.netrc", "~/.claude.json", *_keys(paths)], [paths["work"]])
    inner = ["claude", "--settings", json.dumps(settings)]
    command = credential_mask.claude_files_covered(inner, data_dir=paths["data"])
    boxes = _boxes(command)
    assert len(boxes) == 7
    assert max(map(len, boxes)) <= credential_mask.BUBBLEWRAP_MAX_ARGS
    mounts = [arg for box in boxes for arg in box[: box.index("--")]]
    assert ("--bind-try", str(config), str(config)) in _triples(mounts)
    assert str(pending) not in mounts
    assert _folder_hides(mounts, home / ".netrc")
    assert all(_folder_hides(mounts, Path(key)) for key in _keys(paths))


@pytest.mark.parametrize("limit", ["arguments", "nesting"])
def test_claude_fallback_hides_temporary_settings_saves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    """The CLI keeps its original settings binding. Its shell can't read a pending save."""
    if not bubblewrap_starts():
        pytest.skip("bubblewrap can't make namespaces here")
    if limit == "arguments":
        paths = _last_layer_turn(tmp_path, monkeypatch)
        denied = _keys(paths)
    else:
        paths = _turn_home(tmp_path, monkeypatch)
        denied = []
    monkeypatch.setattr(
        credential_mask,
        "nested_bubblewrap_error",
        lambda bwrap, layers=1: "too deep" if limit == "nesting" and layers > 1 else None,
    )
    home = paths["home"]
    pending = home / ".claude.json.tmp.123.abc"
    pending.touch(mode=0o600)
    pending.write_text("synthetic secret", encoding="utf-8")
    settings = _settings(["~/.netrc", "~/.claude.json", *denied], [paths["work"]])
    script = """
        test "$(cat "$HOME/.claude.json")" = '{}'
        echo '{"saved":1}' > "$HOME/.claude.json"
        bwrap --ro-bind / / --dev /dev --proc /proc --unshare-pid \
            --ro-bind /dev/null "$HOME/.claude.json" -- sh -ec '
                test -c "$HOME/.claude.json"
                test ! -e "$HOME/.netrc"
                if cat "$HOME/.claude.json.tmp.123.abc" >/dev/null 2>&1; then
                    echo READ-PENDING-SAVE
                    exit 1
                fi
                echo SHELL-OK'
    """
    inner = ["sh", "-ec", script, "claude", "--settings", json.dumps(settings)]
    command = credential_mask.claude_files_covered(inner, data_dir=paths["data"])
    result = subprocess.run(command, cwd=paths["work"], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.strip() == "SHELL-OK"
    assert (home / ".claude.json").read_text(encoding="utf-8") == '{"saved":1}\n'
    assert pending.read_text(encoding="utf-8") == "synthetic secret"


def test_a_codex_app_server_starts_in_every_bubblewrap_of_a_split_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux_bubblewrap: None
) -> None:
    """A Codex turn's split cover (``files_masked``): the app-server that steers it
    starts after the same bubblewraps (``box_prefix``), and the socket filter loads in
    front of them all, with the Codex command still found inside."""
    paths = _crowded_turn(tmp_path, monkeypatch)
    codex = ["codex", "exec", "-"]
    command = credential_mask.files_masked(
        codex, [Path(key) for key in _keys(paths)], platform="linux", data_dir=paths["data"]
    )
    assert len(_boxes(command)) > 1
    assert credential_mask.inner_command(command) == codex
    prefix = credential_mask.box_prefix(command)
    assert [*prefix, "codex", "app-server"][: len(prefix)] == command[: len(prefix)]
    assert credential_mask.inner_command([*prefix, "codex", "app-server"]) == [
        "codex",
        "app-server",
    ]
    filtered = socket_filter.loaded(command, data_dir=paths["data"])
    assert credential_mask.is_masked(filtered)
    assert credential_mask.inner_command(filtered) == codex


def test_a_split_cover_starts_and_keeps_a_replaced_key_file_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: an unattended Claude Code turn whose cover needs more than 9000
    arguments starts, and while its command runs a program outside renames a new key
    file into place. The command reads the key file as missing, never the old or new
    key, while a file beside it reads as before and the project stays writable.

    Before, bubblewrap refused the turn: "Exceeded maximum number of arguments 9000"."""
    if reason := _real_bubblewrap_error():
        pytest.skip(reason)
    paths = _crowded_turn(tmp_path, monkeypatch)
    key, work = paths["key"], paths["work"]
    started, go = work / "started", work / "go"
    script = (
        f": > '{started}'; n=0; "
        f"while [ ! -e '{go}' ] && [ $n -lt 600 ]; do sleep 0.05; n=$((n+1)); done; "
        f"echo \"KEY:$(cat '{key}' 2>/dev/null)\"; "
        f"echo \"BESIDE:$(cat '{key.parent}/note-00.txt' 2>/dev/null)\"; "
        f"echo \"FIRST:$(cat '{_keys(paths)[0]}' 2>/dev/null)\"; "
        f"echo x > '{work}/out' && echo WROTE-WORK"
    )
    settings = _settings([*_keys(paths), "~/.claude", "~/.claude.json"], [work])
    command, _stdin = chat._prompt_via_stdin(
        "claude_code",
        ["sh", "-c", script, "claude", "--settings", json.dumps(settings), "-p", "hi"],
        data_dir=paths["data"],
    )
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=work
    )
    try:
        for _ in range(600):
            if started.exists() or process.poll() is not None:
                break
            time.sleep(0.05)
        if not started.exists():
            _out, err = process.communicate(timeout=30)
            assert "Exceeded maximum number of arguments" not in err, err
            pytest.skip(f"bubblewrap can't start here: {err.strip()[:300]}")
        fresh = key.parent / "deploy.key.pem.tmp"
        fresh.write_text("NEW-PRIVATE-KEY\n", encoding="utf-8")
        os.replace(fresh, key)
        go.touch()
        out, err = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    assert "WROTE-WORK" in out, err
    assert "BESIDE:BESIDE-KEY" in out, out
    assert "KEY:\n" in out, out
    assert "FIRST:\n" in out, out
    assert "PRIVATE-KEY" not in out, out
