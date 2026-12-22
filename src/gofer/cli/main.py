# ruff: noqa: E402
from __future__ import annotations

import sys

if sys.argv[1:2] == ["slot"]:
    # Command slot wrappers and the Claude Code hook run on every gated command
    # and shell call. Loading the full CLI first would add most of a second.
    from gofer.core.command_slots import main as _slot_main

    raise SystemExit(_slot_main(sys.argv[2:]))

if sys.argv[1:2] == ["git-hook"]:
    # Git runs this before every commit while Settings > Rem > Remove Co-authored-by
    # lines is on (gofer.core.commit_attribution); it must not load the full CLI.
    from gofer.utils.commit_trailers import hook_main as _git_hook_main

    raise SystemExit(_git_hook_main(sys.argv[2:]))

if sys.argv[1:2] == ["_pdf-text"]:
    # Second Brain reads each PDF in a child process it can stop (gofer.ui.brain_pdf).
    # The packaged app starts itself with this argument; the child loads only pypdf.
    from gofer.ui.brain_pdf import child_main as _pdf_text_main

    raise SystemExit(_pdf_text_main(sys.argv[2:]))

if sys.argv[1:2] == ["_mcp-launch"]:
    # The packaged app starts an unattended turn's local MCP servers through itself, in
    # a folder no turn can write (gofer.core.mcp_launch); it loads only the standard library.
    from gofer.core.mcp_launch import main as _mcp_launch_main

    raise SystemExit(_mcp_launch_main(sys.argv[2:]))

if sys.argv[1:3] == ["ui", "second-brain"]:
    # Rem starts this MCP server for every provider turn. Serve it without building
    # the full command tree; help and unusual arguments fall through to Typer below.
    from gofer.cli.commands.second_brain import fast_main as _second_brain_main

    _second_brain_exit = _second_brain_main(sys.argv[3:])
    if _second_brain_exit is not None:
        raise SystemExit(_second_brain_exit)

from pathlib import Path

import typer

from gofer.cli.commands import (
    api,
    brain,
    doctor,
    jev,
    provider,
    rattish,
    rattish_triggers,
    rem,
    rem_api,
    schema,
    social,
    system,
    tickets,
    tokens,
    workflow,
    workflows,
)
from gofer.utils.version import installed_version

app = typer.Typer(
    name="Raticode",
    help=(
        "Raticode command line tools. Workflows are written in Rattish: Raticode rattish "
        "docs --format json lists the installed language docs, contracts and schemas. "
        "Commands that print records, such as lists and status, accept --format json. "
        "Commands that talk to a running backend print a JSON envelope by default; the "
        "others print bare JSON data with --format json. Errors go to stderr."
    ),
    no_args_is_help=True,
)
app.add_typer(workflow.app, name="workflow")
app.add_typer(provider.app, name="provider")
app.add_typer(rattish.app, name="rattish")
app.add_typer(rem.app, name="rem")
rem_api.register(rem.app)
app.add_typer(tickets.app, name="tickets")
app.add_typer(tickets.selfwork_app, name="selfwork")
app.add_typer(tokens.app, name="tokens")
# Thin clients of a running backend (`Raticode serve --headless`); see the CLI headless guide.
workflows.register(rattish.app, rattish_triggers.app)
app.add_typer(brain.app, name="brain")
app.add_typer(social.app, name="social")
app.add_typer(system.usage_app, name="usage")
app.add_typer(system.projects_app, name="projects")
app.add_typer(system.devices_app, name="devices")
app.add_typer(system.computers_app, name="computers")
app.add_typer(system.threads_app, name="threads")
system.register_provider_commands(provider.app)
provider.app.add_typer(jev.app, name="jev")
app.command("doctor")(doctor.doctor)
app.command("schema")(schema.schema_command)
app.command("api")(api.api_command)
app.command("wait")(api.wait_command)
app.command("completion")(api.completion_command)


ui_app = typer.Typer(help="Run the workflow studio API", no_args_is_help=True)
app.add_typer(ui_app, name="ui")


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"Raticode {installed_version() or '0.0.0+source'}")
        raise typer.Exit()


@app.callback()
def main(
    show_version: bool = typer.Option(
        False,
        "--version",
        callback=_show_version,
        is_eager=True,
        help="Show the installed version and exit.",
    ),
    non_interactive: bool = typer.Option(
        False,
        "--non-interactive",
        help="Never prompt; commands that need confirmation fail unless given --yes. "
        "Same as RATICODE_NON_INTERACTIVE=1.",
    ),
) -> None:
    """Raticode command line tools."""
    if non_interactive:
        import os

        from gofer.cli.client import ENV_NON_INTERACTIVE

        os.environ[ENV_NON_INTERACTIVE] = "1"


@ui_app.command("second-brain", hidden=True)
def second_brain(
    root: Path = typer.Option(..., "--root"),
    report_format: str = typer.Option("md", "--report-format"),
    report_theme: str = typer.Option("auto", "--report-theme"),
    library_data_dir: Path | None = typer.Option(None, "--library-data-dir"),
    brain_id: list[str] | None = typer.Option(None, "--brain-id"),
    thread_id: str = typer.Option("", "--thread-id"),
    project_root: str = typer.Option("", "--project-root"),
    provider: str = typer.Option("", "--provider"),
    model: str = typer.Option("", "--model"),
    memory_folder: bool = typer.Option(False, "--memory-folder"),
    report_theme_file: Path | None = typer.Option(None, "--report-theme-file"),
    task_report_tool: bool = typer.Option(False, "--task-report-tool"),
    private_brain_folder: list[Path] | None = typer.Option(None, "--private-brain-folder"),
) -> None:
    """Serve the native Rem knowledge tools over MCP stdio."""
    from gofer.cli.commands.second_brain import run_second_brain

    run_second_brain(
        root,
        report_format,
        report_theme,
        library_data_dir,
        brain_id,
        {
            "threadId": thread_id,
            "projectRoot": project_root,
            "provider": provider,
            "model": model,
        },
        memory_folder,
        report_theme_file,
        task_report_tool,
        private_brain_folder,
    )


_HOST_OPTION = typer.Option(
    "127.0.0.1", "--host", help="API bind host. Headless mode accepts only loopback addresses."
)
_PORT_OPTION = typer.Option(
    8765, "--port", help="API bind port. Use 0 to let the OS choose a free port."
)
_DATA_DIR_OPTION = typer.Option(
    None,
    "--data-dir",
    help=(
        "Raticode data folder for global settings, schedules, registries, and app "
        "state. Defaults to RATICODE_DATA_DIR, GOFER_DATA_DIR, then the standard location."
    ),
)
_HEADLESS_OPTION = typer.Option(
    False,
    "--headless",
    help=(
        "Run with no desktop window: listen on loopback only, write the owner token and "
        "endpoint to owner-only files in <data>/headless/, and load Rem's settings from a file."
    ),
)
_TOKEN_FILE_OPTION = typer.Option(
    None,
    "--token-file",
    help="Headless: read the owner token from this owner-only file (mode 600) instead.",
)
_SECRETS_DIR_OPTION = typer.Option(
    None,
    "--secrets-dir",
    help=(
        "Headless: read keychain secrets (Jev key, usage reporting credentials, "
        " workflow secrets) from owner-only files (mode 600) in this "
        "folder when there is no system keychain. Defaults to $CREDENTIALS_DIRECTORY from "
        "systemd. Read-only."
    ),
)
_REM_SETTINGS_OPTION = typer.Option(
    None,
    "--rem-settings",
    help="Headless: Rem settings JSON. Defaults to <data>/headless/rem-settings.json.",
)


def _serve(
    host: str,
    port: int,
    data_dir: Path | None,
    headless: bool,
    token_file: Path | None,
    rem_settings: Path | None,
    secrets_dir: Path | None = None,
) -> None:
    from gofer.ui.headless import HeadlessError
    from gofer.ui.server import serve

    if not headless and (
        token_file is not None or rem_settings is not None or secrets_dir is not None
    ):
        typer.echo("--token-file, --rem-settings and --secrets-dir need --headless.", err=True)
        raise typer.Exit(2)
    # Some backend modules find the data folder through GOFER_DATA_DIR rather than the
    # folder passed to serve(), so --data-dir must set it or their files land in the
    # standard folder. RATICODE_DATA_DIR is honored too, as the CLI's clients do.
    import os

    from gofer.cli.client import resolve_data_dir
    from gofer.utils.paths import DATA_DIR_ENV

    data_dir = resolve_data_dir(data_dir).absolute()
    os.environ[DATA_DIR_ENV] = str(data_dir)
    try:
        serve(
            host=host,
            port=port,
            data_dir=data_dir,
            headless=headless,
            token_file=token_file,
            rem_settings=rem_settings,
            secrets_dir=secrets_dir,
        )
    except HeadlessError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc


@app.command("serve")
def serve_command(
    host: str = _HOST_OPTION,
    port: int = _PORT_OPTION,
    data_dir: Path | None = _DATA_DIR_OPTION,
    headless: bool = _HEADLESS_OPTION,
    token_file: Path | None = _TOKEN_FILE_OPTION,
    rem_settings: Path | None = _REM_SETTINGS_OPTION,
    secrets_dir: Path | None = _SECRETS_DIR_OPTION,
) -> None:
    """Run the Raticode backend API. Add --headless for servers and containers."""
    _serve(host, port, data_dir, headless, token_file, rem_settings, secrets_dir)


@ui_app.command("serve")
def serve_ui(
    host: str = _HOST_OPTION,
    port: int = _PORT_OPTION,
    data_dir: Path | None = _DATA_DIR_OPTION,
    headless: bool = _HEADLESS_OPTION,
    token_file: Path | None = _TOKEN_FILE_OPTION,
    rem_settings: Path | None = _REM_SETTINGS_OPTION,
    secrets_dir: Path | None = _SECRETS_DIR_OPTION,
) -> None:
    """Serve JSON endpoints used by the React workflow studio (same as Raticode serve)."""
    _serve(host, port, data_dir, headless, token_file, rem_settings, secrets_dir)


@ui_app.command("browser", hidden=True)
def browser(
    capability_file: Path = typer.Option(..., "--capability-file"),
) -> None:
    """Serve Rem's tools for Raticode's browser tabs over MCP stdio."""
    from gofer.ui.browser_tools import serve_browser

    serve_browser(capability_file)


@ui_app.command("computer", hidden=True)
def computer(
    capability_file: Path = typer.Option(..., "--capability-file"),
    next_wait: int = typer.Option(0, "--next-wait"),
) -> None:
    """Serve RT Computer Use's tools for this computer's screen over MCP stdio."""
    from gofer.ui.computer_tools import serve_computer

    serve_computer(capability_file, next_wait)


@ui_app.command("reports", hidden=True)
def reports(
    root: Path = typer.Option(..., "--root"),
    report_format: str = typer.Option("html", "--report-format"),
    report_theme_file: Path | None = typer.Option(None, "--report-theme-file"),
) -> None:
    """Serve native report output tools over MCP stdio."""
    from gofer.ui.report_outputs import serve_reports
    from gofer.ui.report_themes import read_theme_file

    serve_reports(
        root,
        report_format,
        read_theme_file(report_theme_file) if report_theme_file is not None else None,
    )


@app.command("licenses")
def export_licenses(
    output: Path = typer.Option(
        ..., "--output", help="New directory for licenses and source archives"
    ),
) -> None:
    """Export the third-party notices bundled with this build."""
    import shutil
    import sys

    frozen_root = getattr(sys, "_MEIPASS", None)
    root = Path(frozen_root) if frozen_root else Path(__file__).resolve().parents[3] / "dist"
    bundle = root / "third-party-licenses"
    if not (bundle / "inventory.json").is_file():
        typer.echo(
            "License bundle is missing. Build the backend before exporting notices.", err=True
        )
        raise typer.Exit(1)
    try:
        shutil.copytree(bundle, output)
    except OSError as exc:
        typer.echo(f"Could not export licenses: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Exported licenses and sources to {output.resolve()}")


if __name__ == "__main__":
    app()
