"""``Raticode rem commits``: which Rem made each commit of its tasks' work, and landing rates.

Raticode records the Rem of each commit on a Rem task's worktree branch itself, outside
the commit; see website/docs/rem/rems.md. Every command is one API call to the running
backend.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import typer

from gofer.cli import client_options as opts
from gofer.cli.client import CommandResult
from gofer.cli.commands import _backend as backend

commits_app = typer.Typer(
    help="Which Rem made each commit of its tasks' work, and each Rem's landing rate.",
    no_args_is_help=True,
)


@commits_app.command("list")
def commits_list(
    project: Path = typer.Argument(..., help="An open project folder"),
    output: opts.Output = opts.OutputFormat.json,
    endpoint: opts.EndpointUrl = None,
    token_file: opts.TokenFile = None,
    data_dir: opts.DataDir = None,
) -> None:
    """List the recorded commits of a project with the Rem that made each."""
    folder = str(project.expanduser().resolve())

    def body(client: Any, out: Any) -> CommandResult:
        data = client.get("/rem/commits", query={"project": folder})
        names = {item["id"]: item["name"] for item in data.get("rems") or []}
        lines = [f"{h[:12]} {names.get(o, o)}" for h, o in (data.get("commits") or {}).items()]
        return CommandResult(data=data, text="\n".join(lines) or "No recorded commits.")

    backend.run("rem commits list", output, (endpoint, token_file, data_dir), body)


@commits_app.command("landing")
def commits_landing(
    since: str | None = typer.Option(
        None, "--since", help="First day, YYYY-MM-DD (default: 7 days before --until)"
    ),
    until: str | None = typer.Option(None, "--until", help="Last day, YYYY-MM-DD (default: today)"),
    project: Path | None = typer.Option(None, "--project", help="Only this open project"),
    branch: str | None = typer.Option(
        None, "--branch", help="Count only landings on this branch, such as dev"
    ),
    output: opts.Output = opts.OutputFormat.json,
    endpoint: opts.EndpointUrl = None,
    token_file: opts.TokenFile = None,
    data_dir: opts.DataDir = None,
) -> None:
    """Each Rem's commits, how many landed and its landing rate, for a range of days."""
    query = {
        key: value
        for key, value in (
            ("since", since),
            ("until", until),
            ("project", str(project.expanduser().resolve()) if project else None),
            ("branch", branch),
        )
        if value
    }

    def body(client: Any, out: Any) -> CommandResult:
        data = client.get("/rem/commits/landing", query=query)
        lines = [f"{data.get('since')} to {data.get('until')}"]
        for item in data.get("rems") or []:
            rate = item.get("landing_rate")
            shown = "no commits" if rate is None else f"{round(rate * 100)}% landed"
            lines.append(
                f"{item.get('name')}: {item.get('landed')} of {item.get('commits')} ({shown})"
            )
        return CommandResult(data=data, text="\n".join(lines))

    backend.run("rem commits landing", output, (endpoint, token_file, data_dir), body)
