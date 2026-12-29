"""The CLI parity manifest keeps the CLI in step with the backend, the phone and the window.

docs/cli-parity.json maps every backend HTTP route (one key per body action where a
request field picks what happens), every phone operation and protocol message, and
every request the desktop window sends to Electron to the CLI command that covers it,
or to a named exclusion with a written reason. These tests fail when one is added
without either, when the manifest names a command that doesn't exist, or when a
command isn't catalogued. Fix a failure by adding a CLI command or an exclusion to
the manifest, and describe a new command or exclusion in
website/docs/reference/cli-headless.md.

website/docs/reference/cli-commands.md is generated from the command tree, so every
command, option and help text is on the website. Regenerate it with
``python3 scripts/generate-cli-reference.py`` after changing a command.
"""

from __future__ import annotations

import ast
import copy
import importlib.util
import json
import re
import textwrap
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from gofer.ui.routes import Route, RouteTable
from tests.helpers.cli_parity import (
    ROOT,
    UnreadableRoute,
    _expand_body_actions,
    backend_routes,
    body_actions,
    cli_commands,
    electron_requests,
    load_manifest,
    mapped_commands,
    phone_messages,
    phone_operations,
    table_routes,
)

GUIDE = ROOT / "website/docs/reference/cli-headless.md"
COMMAND_KINDS = {"backend", "offline", "hidden"}
# Manifest sections that map one surface each to commands or exclusions.
SURFACES = ("routes", "phoneOperations", "phoneMessages", "electron")


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    return load_manifest()


def _check_entries(kind: str, entries: dict[str, Any], manifest: dict[str, Any]) -> None:
    commands = cli_commands()
    for key, entry in entries.items():
        has_cli = "cli" in entry
        has_exclusion = "excluded" in entry
        assert has_cli != has_exclusion, f"{kind} {key!r} needs exactly one of cli or excluded"
        if has_exclusion:
            assert entry["excluded"] in manifest["exclusions"], (
                f"{kind} {key!r} names an unknown exclusion {entry['excluded']!r}"
            )
    missing = sorted(mapped_commands(entries.values()) - set(commands))
    assert not missing, f"The manifest maps {kind}s to commands that don't exist: {missing}"


def test_every_backend_route_has_a_command_or_exclusion(manifest) -> None:
    routes = backend_routes()
    listed = set(manifest["routes"])
    unmapped = sorted(routes - listed)
    assert not unmapped, (
        "These backend routes have no CLI command or written exclusion in "
        f"docs/cli-parity.json: {unmapped}"
    )
    stale = sorted(listed - routes)
    assert not stale, f"docs/cli-parity.json lists routes the backend no longer has: {stale}"
    _check_entries("route", manifest["routes"], manifest)


def test_every_phone_operation_has_a_command_or_exclusion(manifest) -> None:
    operations = phone_operations()
    listed = set(manifest["phoneOperations"])
    assert not sorted(operations - listed), (
        "These phone operations have no CLI command or written exclusion in "
        f"docs/cli-parity.json: {sorted(operations - listed)}"
    )
    assert not sorted(listed - operations), (
        f"docs/cli-parity.json lists phone operations that no longer exist: "
        f"{sorted(listed - operations)}"
    )
    _check_entries("phone operation", manifest["phoneOperations"], manifest)


def _check_surface(kind: str, found: set[str], listed: dict[str, Any]) -> None:
    missing = sorted(found - set(listed))
    assert not missing, (
        f"These {kind}s have no CLI command or written exclusion in docs/cli-parity.json: {missing}"
    )
    stale = sorted(set(listed) - found)
    assert not stale, f"docs/cli-parity.json lists {kind}s that no longer exist: {stale}"


def test_every_phone_message_has_a_command_or_exclusion(manifest) -> None:
    _check_surface("phone message", phone_messages(), manifest["phoneMessages"])
    _check_entries("phone message", manifest["phoneMessages"], manifest)


def test_every_desktop_window_request_has_a_command_or_exclusion(manifest) -> None:
    _check_surface("desktop window request", electron_requests(), manifest["electron"])
    _check_entries("desktop window request", manifest["electron"], manifest)


def test_every_command_is_catalogued(manifest) -> None:
    commands = cli_commands()
    catalogued = manifest["commands"]
    assert set(catalogued.values()) <= COMMAND_KINDS
    assert not sorted(set(commands) - set(catalogued)), (
        "Add these commands to the commands section of docs/cli-parity.json: "
        f"{sorted(set(commands) - set(catalogued))}"
    )
    assert not sorted(set(catalogued) - set(commands)), (
        f"docs/cli-parity.json catalogues commands that don't exist: "
        f"{sorted(set(catalogued) - set(commands))}"
    )
    for name, hidden in commands.items():
        assert (catalogued[name] == "hidden") == hidden, f"{name} hidden={hidden}"


def test_exclusions_are_used_and_documented(manifest) -> None:
    used = {
        entry["excluded"]
        for section in SURFACES
        for entry in manifest[section].values()
        if "excluded" in entry
    }
    assert set(manifest["exclusions"]) == used, "Remove unused exclusions or use them"
    guide = GUIDE.read_text(encoding="utf-8")
    for name, reason in manifest["exclusions"].items():
        assert reason.strip(), f"Exclusion {name} needs a written reason"
        assert f"`{name}`" in guide, f"Describe the {name} exclusion in {GUIDE.name}"


def test_backend_commands_are_documented(manifest) -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    undocumented = [
        name
        for name, kind in manifest["commands"].items()
        if kind == "backend" and not re.search(rf"Raticode {re.escape(name)}\b", guide)
    ]
    assert not undocumented, f"Document these commands in {GUIDE.name}: {undocumented}"


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "generate_cli_reference", ROOT / "scripts/generate-cli-reference.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_website_command_index_matches_the_cli() -> None:
    generator = _generator()
    page = generator.PAGE.read_text(encoding="utf-8")
    assert page == generator.render(), (
        f"{generator.PAGE.relative_to(ROOT)} is out of date. "
        "Run: python3 scripts/generate-cli-reference.py"
    )


def test_website_command_index_names_every_visible_command(manifest) -> None:
    page = _generator().PAGE.read_text(encoding="utf-8")
    headings = set(re.findall(r"^### Raticode (.+)$", page, re.MULTILINE))
    visible = {name for name, kind in manifest["commands"].items() if kind != "hidden"}
    assert headings == visible
    sidebar = (ROOT / "website/.vitepress/sidebar.ts").read_text(encoding="utf-8")
    assert "'reference/cli-commands'" in sidebar


def test_command_index_catches_a_changed_option(monkeypatch) -> None:
    import typer

    generator = _generator()
    before = generator.render()
    from gofer.cli.main import app

    command = typer.main.get_command(app)
    monkeypatch.setattr(typer.main, "get_command", lambda _app: command)
    doctor = command.commands["doctor"]  # type: ignore[attr-defined]
    option = next(p for p in doctor.params if "--secrets-dir" in p.opts)
    monkeypatch.setattr(option, "help", "A changed help text.")
    assert "A changed help text." in generator.render()
    assert generator.render() != before


def test_command_index_reads_typer_parameters_without_click_types() -> None:
    # Typer 0.29 dropped click's parameter types and argument names: a parameter
    # describes its annotation instead.
    line = _generator()._param_line

    def descriptor(annotation: Any, **flags: Any) -> SimpleNamespace:
        kinds = ("is_choice", "is_path", "is_ranged", "is_list")
        return SimpleNamespace(annotation=annotation, **{k: flags.get(k, False) for k in kinds})

    def option(opts: list[str], desc: SimpleNamespace, **extra: Any) -> SimpleNamespace:
        fields = {"required": False, "multiple": False, "is_flag": False, "count": False}
        fields |= extra
        return SimpleNamespace(
            param_type_name="option",
            opts=opts,
            secondary_opts=[],
            help="",
            type_descriptor=desc,
            **fields,
        )

    argument = SimpleNamespace(
        param_type_name="argument", name="run_id", metavar=None, required=True, nargs=-1
    )
    assert line(argument) == "- `RUN_ID` (required, repeatable)"
    argument.metavar = "TICKET"
    assert line(argument) == "- `TICKET` (required, repeatable)"
    assert line(option(["--port"], descriptor(int))) == "- `--port` `INT`"
    assert line(option(["--tag"], descriptor(list[str], is_list=True), multiple=True)) == (
        "- `--tag` `STR` (repeatable)"
    )
    assert line(option(["--dir"], descriptor(Path, is_path=True), required=True)) == (
        "- `--dir` `PATH` (required)"
    )
    ranged = descriptor(float, is_ranged=True)
    ranged.ranged_type_name = "float"
    assert line(option(["--interval"], ranged)) == "- `--interval` `FLOAT RANGE`"
    choice = descriptor(str, is_choice=True)
    choice.choices = ("text", "json")
    assert line(option(["--format"], choice)) == "- `--format` `text` / `json`"
    assert line(option(["--quiet"], descriptor(bool), is_flag=True)) == "- `--quiet`"


def test_command_index_text_cannot_break_the_website() -> None:
    escape = _generator()._escape
    assert escape("{{secret.X}} <data> [Legacy] a|b") == (
        "&#123;&#123;secret.X&#125;&#125; &#60;data&#62; &#91;Legacy&#93; a&#124;b"
    )
    assert escape("Use `Raticode rattish` here") == "Use `Raticode rattish` here"
    assert escape("Use `{{x}}` here").count("&#123;") == 2


# The reader itself ----------------------------------------------------------------

_HANDLER = """
class GoferUiRequestHandler:
    def _dispatch_request(self, method):
        try:
            parsed = urlparse(self.path)
        except ValueError:
            return
        try:
            if method == "GET" and parsed.path == "/api/health":
                pass
            if (
                method == "GET"
                and parsed.path.startswith("/api/workflows/")
                and parsed.path.endswith("/logs")
            ):
                pass
            if method == "POST" and parsed.path in {{"/api/chat/steer", "/api/chat/stop"}}:
                if parsed.path == "/api/chat/steer":
                    pass
            {extra}
            if parsed.path == "/api/second-brains":
                self._dispatch_second_brain_request(method)
                return
        finally:
            pass

    def _dispatch_rem_resources_request(self, method):
        pass

"""


def _table(*routes: tuple[str, str]) -> RouteTable:
    table = RouteTable()
    table.add(Route("GET", "/api/rattish/triggers", "_triggers_list"))
    table.add(Route("POST", "/api/worktree-setup/approve", "_worktree_setup_approve", body=0))
    for method, path in routes:
        table.add(Route(method, path, "_handler"))
    return table


def _routes(extra: str = "pass", table: RouteTable | None = None) -> set[str]:
    source = textwrap.dedent(_HANDLER).replace("{extra}", extra).replace("{{", "{")
    return backend_routes(source.replace("}}", "}"), table or _table())


def test_reader_finds_a_newly_added_route() -> None:
    before = _routes()
    assert {
        "GET /api/health",
        "GET /api/workflows/*/logs",
        "POST /api/chat/steer",
        "POST /api/chat/stop",
        "GET /api/rattish/triggers",
        "POST /api/worktree-setup/approve",
    } <= before
    after = _routes('if method == "GET" and parsed.path == "/api/brand-new":\n                pass')
    assert after - before == {"GET /api/brand-new"}


# The routes server.py's dispatchers for triggers, secrets, worktree setup and shortcuts
# answered before they moved into the route table (dev 34decd48's parity reader).
PILOT_ROUTES = {
    "DELETE /api/rattish/secrets/*",
    "DELETE /api/rattish/triggers/*",
    "DELETE /api/workflow-shortcuts/*",
    "GET /api/rattish/secrets",
    "GET /api/rattish/triggers",
    "GET /api/rattish/triggers/*/changes",
    "GET /api/rattish/triggers/budget",
    "GET /api/rattish/triggers/pause",
    "GET /api/workflow-shortcuts",
    "GET /api/workflow-shortcuts/*",
    "GET /api/workflow-shortcuts/*/changes",
    "GET /api/workflow-shortcuts/target",
    "GET /api/worktree-setup",
    "GET /api/worktree-setup/pending",
    "POST /api/rattish/secrets",
    "POST /api/rattish/triggers",
    "POST /api/rattish/triggers/*",
    "POST /api/rattish/triggers/*/approve",
    "POST /api/rattish/triggers/*/rotate-token",
    "POST /api/rattish/triggers/budget",
    "POST /api/rattish/triggers/login",
    "POST /api/rattish/triggers/pause",
    "POST /api/rattish/triggers/preview",
    "POST /api/workflow-shortcuts",
    "POST /api/workflow-shortcuts/*/approve",
    "POST /api/workflow-shortcuts/*/run",
    "POST /api/worktree-setup/approve",
    "POST /api/worktree-setup/revoke",
}


# The Rem home and kanban routes _dispatch_rem_home_request and _rem_kanban_request
# answered before they moved into the route table (dev a7ad6c12's parity reader).
REM_ROUTES = {
    "DELETE /api/rem/memories/*",
    "DELETE /api/rem/rems/*",
    "GET /api/rem/rems",
    "PATCH /api/rem/rems/*",
    "POST /api/rem/rems",
    "DELETE /api/rem/tasks/*",
    "GET /api/rem/calls",
    "GET /api/rem/context",
    "GET /api/rem/conversation",
    "GET /api/rem/conversation-threads/*",
    "GET /api/rem/decisions",
    "GET /api/rem/landing",
    "GET /api/rem/commits",
    "GET /api/rem/commits/landing",
    "GET /api/rem/screenshot-review",
    "GET /api/rem/events",
    "GET /api/rem/history",
    "GET /api/rem/kanban",
    "GET /api/rem/memories",
    "GET /api/rem/messages",
    "GET /api/rem/notices",
    "GET /api/rem/objectives",
    "GET /api/rem/runs/*",
    "GET /api/rem/search",
    "GET /api/rem/tasks",
    "GET /api/rem/tasks/*",
    "GET /api/rem/threads/*",
    "GET /api/rem/threads/*/context",
    "PATCH /api/rem/memories/*",
    "PATCH /api/rem/tasks/*",
    "POST /api/rem/context",
    "POST /api/rem/decisions",
    "POST /api/rem/decisions/paths",
    "POST /api/rem/decisions/scan",
    "POST /api/rem/kanban/participant",
    "POST /api/rem/kanban/patch",
    "POST /api/rem/kanban/report/seen",
    "POST /api/rem/kanban/stop",
    "POST /api/rem/kanban/ticket",
    "POST /api/rem/kanban/timeline",
    "POST /api/rem/kanban/window",
    "POST /api/rem/memories",
    "POST /api/rem/messages",
    "POST /api/rem/messages/*/claim-command",
    "POST /api/rem/messages/*/continue-computer",
    "POST /api/rem/messages/*/route",
    "POST /api/rem/messages/*/take-back",
    "POST /api/rem/messages/*/undo-memory",
    "POST /api/rem/objectives",
    "POST /api/rem/objectives/ask",
    "POST /api/rem/conversation-threads",
    "POST /api/rem/conversation-threads/*",
    "POST /api/rem/read-now",
    "POST /api/rem/reply/cancel",
    "POST /api/rem/typing",
    "POST /api/rem/reset",
    "POST /api/rem/runs/*/acknowledge",
    "POST /api/rem/runs/acknowledge",
    "POST /api/rem/tasks/archive",
    "POST /api/rem/runs/*/cancel",
    "POST /api/rem/runs/*/pause",
    "POST /api/rem/runs/*/resume",
    "POST /api/rem/runs/*/retry_review",
    "POST /api/rem/runs/*/run_there",
    "POST /api/rem/runs/*/wake",
    "POST /api/rem/tasks",
    "POST /api/rem/tasks/*/pause",
    "POST /api/rem/tasks/*/run",
    "POST /api/rem/tasks/*/workflow",
    "POST /api/rem/threads/*/messages",
    "PUT /api/rem/kanban/settings",
    "PUT /api/rem/landing",
    "PUT /api/rem/memory-mode",
    "PUT /api/rem/screenshot-review",
}


# Moved out of _dispatch_GET, _dispatch_POST and _dispatch_DELETE with their manifest keys.
WORKFLOW_ROUTES = {
    "DELETE /api/workflows/*",
    "GET /api/workflows",
    "GET /api/workflows/*/approvals",
    "GET /api/workflows/*/document",
    "GET /api/workflows/*/events",
    "GET /api/workflows/*/logs",
    "GET /api/workflows/*/logs/*",
    "GET /api/workflows/*/logs/latest",
    "GET /api/workflows/*/retention",
    "GET /api/workflows/*/run-worktrees",
    "GET /api/workflows/*/tests",
    "GET /api/workflows/*/tests/case-from-run/*",
    "GET /api/workflows/*/tests/results/*",
    "POST /api/workflows",
    "POST /api/workflows/*/approvals/*/approve",
    "POST /api/workflows/*/approvals/*/reject",
    "POST /api/workflows/*/document/analyze",
    "POST /api/workflows/*/document/mutate",
    "POST /api/workflows/*/document/save",
    "POST /api/workflows/*/duplicate",
    "POST /api/workflows/*/logs/prune",
    "POST /api/workflows/*/metadata",
    "POST /api/workflows/*/plan",
    "POST /api/workflows/*/rename",
    "POST /api/workflows/*/retention",
    "POST /api/workflows/*/run",
    "POST /api/workflows/*/runs/*/resume",
    "POST /api/workflows/*/runs/*/stop",
    "POST /api/workflows/*/stop",
    "POST /api/workflows/*/tests",
    "POST /api/workflows/*/tests/estimate",
    "POST /api/workflows/*/tests/results/*/stop",
    "POST /api/workflows/*/tests/run",
    "POST /api/workflows/convert-toml",
}


# Rem's chat routes, moved out of _dispatch_GET, _dispatch_POST and _dispatch_DELETE
# with the keys the if-chain reader gave them.
CHAT_ROUTES = {
    "DELETE /api/chat",
    "DELETE /api/chat/threads/*",
    "GET /api/chat/attachments/locate",
    "GET /api/chat/events",
    "GET /api/chat/providers",
    "GET /api/chat/steering",
    "GET /api/chat/transcribe/engines",
    "GET /api/chat/transcribe/model",
    "POST /api/chat",
    "POST /api/chat/attachments",
    "POST /api/chat/attachments/copy",
    "POST /api/chat/changes/redo",
    "POST /api/chat/changes/undo",
    "POST /api/chat/commit-message",
    "POST /api/chat/steer",
    "POST /api/chat/stop",
    "POST /api/chat/stream",
    "POST /api/chat/transcribe",
    "POST /api/chat/transcribe/cancel",
    "POST /api/chat/transcribe/chunk",
    "POST /api/chat/transcribe/engines",
    "POST /api/chat/transcribe/engines/test",
    "POST /api/chat/transcribe/finish",
    "POST /api/chat/transcribe/model",
    "POST /api/chat/transcribe/prepare",
    "POST /api/chat/transcribe/start",
    "POST /api/chat/voice-tidy",
    "POST /api/chat/computer-queue",
}


# Rattish runs, cache and starters and MCP tools, moved out of _dispatch_request. One key
# is narrower than the if-chain's: mcp-tools answered every method
# ("* /api/rem-resources/mcp-tools").
INLINE_ROUTES = {
    "DELETE /api/rattish/cache",
    "GET /api/rattish/cache",
    "GET /api/rattish/runs",
    "GET /api/rattish/runs/*/changes",
    "GET /api/rattish/runs/*/failure",
    "GET /api/rattish/starters",
    "GET /api/rem-resources/mcp-tools",
    "POST /api/rattish/runs/*/discard",
    "POST /api/rattish/runs/*/land",
    "POST /api/rattish/runs/*/rerun",
}


# The provider, usage, computers, classifier, device, Rattish bundle and single routes,
# the last ones moved out of _dispatch_GET, _dispatch_POST and _dispatch_DELETE before
# those were deleted.
FINAL_ROUTES = {
    "DELETE /api/classifiers/jev/key",
    "DELETE /api/provider/profiles/*",
    "GET /api/classifiers/jev",
    "GET /api/computers",
    "GET /api/computers/placement",
    "POST /api/computer/activity",
    "POST /api/computer/phone-phrase",
    "POST /api/computer/rem-answer",
    "POST /api/computer/rem-check",
    "POST /api/computer/goal-stop",
    "GET /api/devices",
    "GET /api/doctor",
    "GET /api/generation-jobs",
    "GET /api/health",
    "GET /api/instance/proof",
    "GET /api/link-preview",
    "GET /api/media-image",
    "GET /api/provider/accounts",
    "GET /api/provider/auth",
    "GET /api/provider/capabilities",
    "GET /api/provider/claude-accounts",
    "GET /api/provider/commit-settings",
    "GET /api/provider/profiles",
    "GET /api/provider/voice-tidy",
    "GET /api/retention",
    "GET /api/usage/alerts",
    "GET /api/usage/credentials",
    "GET /api/usage/overview",
    "GET /api/usage/verified-work",
    "POST /api/classifiers/jev/check",
    "POST /api/classifiers/jev/key",
    "POST /api/classifiers/jev/settings",
    "POST /api/computers",
    "POST /api/computers/placement",
    "POST /api/desktop/path-grants",
    "POST /api/devices",
    "POST /api/generation-jobs",
    "POST /api/generation-jobs/dismiss",
    "POST /api/projects/open",
    "POST /api/provider/accounts",
    "POST /api/provider/auth",
    "POST /api/provider/claude-accounts",
    "POST /api/provider/commit-message/clean",
    "POST /api/provider/commit-settings",
    "POST /api/provider/profiles",
    "POST /api/provider/profiles/*/check",
    "POST /api/provider/settings",
    "POST /api/provider/voice-tidy",
    "POST /api/rattish/workflows/*/export",
    "POST /api/rattish/workflows/import",
    "POST /api/rattish/workflows/import/preview",
    "POST /api/report-themes/generate",
    "POST /api/retention",
    "POST /api/usage/alerts",
    "POST /api/usage/credentials",
    "POST /api/usage/refresh",
}

# Paths _dispatch_request still hands to a dispatcher of their own: body-action APIs
# and social posts. Exact paths, then prefixes that cover their subpaths too.
DISPATCHED_PATHS = {"/api/second-brains", "/api/rem-resources"}
DISPATCHED_PREFIXES = ("/api/social",)


def _dispatched(key: str) -> bool:
    path = key.split(" ", 1)[1].split("#", 1)[0]
    return path in DISPATCHED_PATHS or any(
        path == prefix or path.startswith(prefix + "/") for prefix in DISPATCHED_PREFIXES
    )


def test_route_table_declares_every_moved_route() -> None:
    assert len(REM_ROUTES) == 74
    assert len(WORKFLOW_ROUTES) == 34
    assert len(CHAT_ROUTES) == 28
    assert len(INLINE_ROUTES) == 10
    assert len(FINAL_ROUTES) == 56
    assert table_routes() == (
        PILOT_ROUTES | REM_ROUTES | WORKFLOW_ROUTES | CHAT_ROUTES | INLINE_ROUTES | FINAL_ROUTES
    )
    routes = backend_routes()
    body_routes = {"POST /api/rem/kanban/ticket", "POST /api/devices"}
    moved = PILOT_ROUTES | REM_ROUTES | WORKFLOW_ROUTES | CHAT_ROUTES | INLINE_ROUTES | FINAL_ROUTES
    assert moved - body_routes <= routes
    # A body-action route reads as one key per action, as it did from the if-chain.
    assert "POST /api/rem/kanban/ticket#move" in routes
    assert "POST /api/devices#workspace_exchange" in routes


def test_every_manifest_route_outside_the_dispatchers_is_read_from_the_table(
    manifest,
) -> None:
    table = table_routes()
    keys = [key for key in manifest["routes"] if not _dispatched(key)]
    assert len(keys) > 200
    assert sorted(key for key in keys if key.split("#", 1)[0] not in table) == []
    # Nothing the dispatchers answer is in the table.
    assert not {key for key in table if _dispatched(key)}


def test_server_has_no_method_dispatchers_left() -> None:
    from tests.helpers.cli_parity import SERVER

    tree = ast.parse(SERVER.read_text())
    names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert not names & {f"_dispatch_{verb}" for verb in ("GET", "POST", "PUT", "DELETE", "OPTIONS")}
    assert "getattr(self, f'_dispatch_{method}'" not in ast.unparse(tree)


def test_every_chat_manifest_key_is_a_route_table_key(manifest) -> None:
    chat = {key for key in manifest["routes"] if key.split(" ", 1)[1].startswith("/api/chat")}
    assert chat == CHAT_ROUTES
    assert chat <= table_routes()


def test_reader_finds_a_route_added_to_the_table() -> None:
    before = _routes()
    after = _routes(table=_table(("PATCH", "/api/brand-new/{item_id}/rename")))
    # A {param} segment reads as * in the key, as the manifest writes it.
    assert after - before == {"PATCH /api/brand-new/*/rename"}


def test_route_table_refuses_a_duplicate_key() -> None:
    with pytest.raises(ValueError, match="Two routes"):
        _table(("GET", "/api/x/{a}"), ("GET", "/api/x/{b}"))


def test_reader_refuses_a_route_in_both_the_table_and_an_if_chain() -> None:
    with pytest.raises(UnreadableRoute, match="both in the route table"):
        _routes(table=_table(("GET", "/api/health")))


def test_reader_finds_a_route_nested_in_another_routes_body() -> None:
    before = _routes()
    nested = (
        'if method == "GET" and parsed.path.startswith("/api/workflows/")'
        ' and parsed.path.endswith("/logs"):\n'
        '                if parsed.path.endswith("/brand-new/logs"):\n'
        "                    pass"
    )
    assert _routes(nested) - before == {"GET /api/workflows/*/brand-new/logs"}
    # A nested check that only repeats its route adds nothing.
    same = (
        'if method == "GET" and parsed.path == "/api/health":\n'
        '                if parsed.path == "/api/health":\n'
        "                    pass"
    )
    assert _routes(same) == before


def test_reader_refuses_a_nested_check_that_cannot_match() -> None:
    nested = (
        'if parsed.path == "/api/health":\n'
        '                if parsed.path == "/api/other":\n'
        "                    pass"
    )
    with pytest.raises(UnreadableRoute, match="never match"):
        _routes(nested)


def test_reader_gives_each_body_action_its_own_route() -> None:
    from tests.helpers.cli_parity import KANBAN

    source = KANBAN.read_text()
    actions = body_actions("POST /api/rem/kanban/ticket")
    assert {"create", "move", "approve", "decline", "comment"} <= actions
    archive = 'elif action == "archive":\n            pass\n        elif action == "comment":'
    added = source.replace('elif action == "comment":', archive)
    assert added != source
    assert body_actions("POST /api/rem/kanban/ticket", added) - actions == {"archive"}
    routes = _expand_body_actions({"POST /api/rem/kanban/ticket", "GET /api/health"})
    assert "POST /api/rem/kanban/ticket" not in routes
    assert "POST /api/rem/kanban/ticket#move" in routes
    assert "GET /api/health" in routes


def test_device_settings_actions_are_each_checked() -> None:
    routes = backend_routes()
    for action in ("wake_computer", "workspace_exchange", "host_template", "authorize_thread"):
        assert f"POST /api/devices#{action}" in routes
    assert "POST /api/devices" not in routes


def test_reader_finds_new_phone_messages_and_actions() -> None:
    from tests.helpers.cli_parity import PROTOCOL

    schema = json.loads(PROTOCOL.read_text())
    before = phone_messages(schema)
    assert {"thread.create", "job.submit", "approval.resolve#deny"} <= before
    assert not {key for key in before if key.startswith("desktop.")}
    changed = copy.deepcopy(schema)
    changed["properties"]["type"]["enum"].append("thread.export")
    for rule in changed["allOf"]:
        if rule["if"]["properties"]["type"]["const"] == "thread.manage":
            rule["then"]["properties"]["payload"]["properties"]["action"]["enum"].append("rename")
        if rule["if"]["properties"]["type"]["const"] == "desktop.action":
            rule["then"]["properties"]["payload"]["properties"]["op"]["enum"].append("rem.export")
    assert phone_messages(changed) - before == {"thread.export", "thread.manage#rename"}
    assert phone_operations(changed) - phone_operations(schema) == {"rem.export"}


def test_reader_finds_new_desktop_window_requests(tmp_path: Path) -> None:
    from tests.helpers.cli_parity import ELECTRON

    root = tmp_path / "electron"
    root.mkdir()
    (root / "ipc-handlers.cjs").write_text(
        (ELECTRON / "ipc-handlers.cjs")
        .read_text()
        .replace(
            '["gofer:clipboard-read", "readClipboard"],',
            '["gofer:clipboard-read", "readClipboard"],\n'
            '  ["gofer:export-thread", "exportThread"],',
        )
    )
    (root / "main.js").write_text('ipcMain.on("gofer:migrate-legacy-projects", migrate);\n')
    found = electron_requests(root)
    assert found - electron_requests() == {"gofer:export-thread"}
    (root / "extra.cjs").write_text("ipcMain.handle('gofer:secret-thing', handler);\n")
    assert "gofer:secret-thing" in electron_requests(root)
    (root / "sneaky.js").write_text("ipcMain.handle(channelName, handler);\n")
    with pytest.raises(UnreadableRoute, match="sneaky.js"):
        electron_requests(root)


def test_relabelled_entries_say_what_they_are(manifest) -> None:
    routes = manifest["routes"]
    assert routes["POST /api/workflows/*/rename"] == {"cli": "workflow rename"}
    assert routes["POST /api/workflows/*/duplicate"] == {"cli": "workflow duplicate"}
    assert routes["DELETE /api/workflows/*"] == {"cli": "workflow rm"}


def test_reader_refuses_a_path_condition_it_cannot_read() -> None:
    with pytest.raises(UnreadableRoute):
        _routes('if re.match(r"/api/x/\\d+", parsed.path):\n                pass')
