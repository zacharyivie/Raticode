"""``Raticode rem rems``: list, add, change and remove the user's Rems.

The default Rem is always there and always named Rem. Each Rem the user adds has its own
name, picture, projects, max threads, self-work switches, models and accounts; see
website/docs/rem/rems.md. Every command is one API call to the running backend.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

import typer

from gofer.cli import client_options as opts
from gofer.cli.client import CliError, CommandResult, ExitCode
from gofer.cli.commands import _backend as backend

rems_app = typer.Typer(
    help="Your Rems: the default Rem and the ones you add, each with its own projects.",
    no_args_is_help=True,
)

_PROJECT = typer.Option(
    None, "--project", help="An enabled project folder; repeat for several (replaces the list)"
)
_PICTURE = typer.Option(
    None, "--picture", help="teal, amber, rose, violet, lime, sky, coral or slate"
)
_FOR = typer.Option(None, "--for", help="What this Rem is for; it reads this on every reply")
_THREADS = typer.Option(None, "--max-threads", min=1, max=16, help="Tasks it may run at once")
_SELF_WORK = typer.Option(None, "--self-work", help="on or off")
_PULL = typer.Option(None, "--pull-backlog", help="on or off: pull backlog tickets when free")
_RETRY = typer.Option(
    None,
    "--retry-blocked",
    help="on or off: pick its own tasks blocked in the last 24 hours back up (on by default)",
)
_APPROVE = typer.Option(
    None,
    "--approve-own",
    help="on or off: approve its own backlog tickets; on needs --confirm-auto-approve",
)
_CONFIRM = typer.Option(
    False,
    "--confirm-auto-approve",
    help="Confirm you want this Rem's self-work to approve its own tickets without asking you",
)
AUTO_APPROVE_WARNING = (
    "With this on, ideas the Rem's self-work research finds go to Backlog already approved, "
    "for as long as self-work runs, without you reading them first; with backlog pulling on, "
    "the Rem then works on them. Add --confirm-auto-approve to turn it on."
)
_CONFIG = typer.Option(
    None,
    "--config",
    help=(
        "Added Rems only: JSON with chat_provider, chat_model, chat_effort, provider, model, "
        "effort and provider_accounts; replaces the Rem's own models and accounts. Rem's "
        "own are set in Settings › Rem or with `rem settings`"
    ),
)

_FALLBACKS = typer.Option(
    None,
    "--fallbacks",
    help=(
        'JSON list of fallback providers in order, such as [{"provider": "codex", "model": '
        '"gpt-5.5"}]; [] clears it. Used for 4 hours when the Rem\'s provider breaks'
    ),
)
_STOP_FALLBACK = typer.Option(
    False, "--stop-fallback", help="Stop using fallback model: go back to the Rem's provider now"
)


def _switch(name: str, value: str | None) -> bool | None:
    if value is None:
        return None
    if value not in {"on", "off"}:
        raise CliError(f"{name} is on or off", code="usage", exit_code=ExitCode.USAGE)
    return value == "on"


def _body(
    *,
    name: str | None = None,
    picture: str | None = None,
    instructions: str | None = None,
    projects: list[str] | None = None,
    max_threads: int | None = None,
    self_work: str | None = None,
    pull_backlog: str | None = None,
    retry_blocked: str | None = None,
    approve_own: str | None = None,
    confirm_auto_approve: bool = False,
    config: str | None = None,
    fallbacks: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if picture is not None:
        body["picture"] = picture
    if instructions is not None:
        body["instructions"] = instructions
    if projects:
        body["projects"] = [str(Path(p).expanduser().resolve()) for p in projects]
    if max_threads is not None:
        body["max_threads"] = max_threads
    for key, flag, value in (
        ("enabled", "--self-work", self_work),
        ("auto_pull_backlog", "--pull-backlog", pull_backlog),
        ("retry_blocked", "--retry-blocked", retry_blocked),
        ("auto_approve_proposals", "--approve-own", approve_own),
    ):
        switched = _switch(flag, value)
        if switched is not None:
            body[key] = switched
    if body.get("auto_approve_proposals") is True:
        if not confirm_auto_approve:
            raise CliError(AUTO_APPROVE_WARNING, code="usage", exit_code=ExitCode.USAGE)
        body["confirm_auto_approve"] = True
    if config is not None:
        try:
            body["config"] = json.loads(config)
        except ValueError:
            raise CliError(
                "--config must be JSON", code="usage", exit_code=ExitCode.USAGE
            ) from None
    if fallbacks is not None:
        try:
            body["fallback_providers"] = json.loads(fallbacks)
        except ValueError:
            raise CliError(
                "--fallbacks must be JSON", code="usage", exit_code=ExitCode.USAGE
            ) from None
    return body


def _listing(data: dict[str, Any]) -> CommandResult:
    lines = []
    for rem in data.get("rems", []):
        names = ", ".join(Path(root).name for root in rem.get("projects") or []) or "no projects"
        work = "self-work on" if (rem.get("self_work") or {}).get("enabled") else "self-work off"
        kind = " (default)" if rem.get("default") else ""
        listed = rem.get("fallback_providers") or []
        backup = (
            "; fallbacks "
            + ", ".join(
                f"{item.get('provider')}" + (f" ({item['model']})" if item.get("model") else "")
                for item in listed
            )
            if listed
            else ""
        )
        now = rem.get("fallback") or {}
        if now.get("kind") == "fallback":
            backup += f"; using fallback {now.get('label')} until {now.get('until')}"
        elif now.get("kind") == "stopped":
            backup += f"; {now.get('text')}"
        lines.append(
            f"{rem.get('name')}{kind} [{rem.get('id')}]: {names}; "
            f"max threads {rem.get('max_threads')}; {work}{backup}"
        )
    return CommandResult(data=data, text="\n".join(lines))


def find_rem(client: Any, rem: str) -> tuple[str, int]:
    """A Rem's id from its id or name, and the list's revision."""
    data = client.get("/rem/rems")
    for item in data.get("rems", []):
        if rem in {item.get("id")} or str(item.get("name", "")).casefold() == rem.casefold():
            return str(item["id"]), int(data.get("revision") or 0)
    raise CliError(f"No Rem named {rem}", code="not_found", exit_code=ExitCode.NOT_FOUND)


@rems_app.command("list")
def rems_list(
    output: opts.Output = opts.OutputFormat.json,
    endpoint: opts.EndpointUrl = None,
    token_file: opts.TokenFile = None,
    data_dir: opts.DataDir = None,
) -> None:
    """List every Rem with its projects, max threads and self-work switch."""
    backend.run(
        "rem rems list",
        output,
        (endpoint, token_file, data_dir),
        lambda client, out: _listing(client.get("/rem/rems")),
    )


@rems_app.command("add")
def rems_add(
    name: str | None = typer.Argument(
        None, help="One word. Leave it out for an unused name from Raticode's rat names"
    ),
    picture: str | None = _PICTURE,
    instructions: str | None = _FOR,
    project: list[str] | None = _PROJECT,
    max_threads: int | None = _THREADS,
    self_work: str | None = _SELF_WORK,
    pull_backlog: str | None = _PULL,
    retry_blocked: str | None = _RETRY,
    approve_own: str | None = _APPROVE,
    confirm_auto_approve: bool = _CONFIRM,
    config: str | None = _CONFIG,
    output: opts.Output = opts.OutputFormat.json,
    endpoint: opts.EndpointUrl = None,
    token_file: opts.TokenFile = None,
    data_dir: opts.DataDir = None,
) -> None:
    """Add a Rem. Without a name it gets a random rat name no Rem uses. It starts with self-work off and Rem's models unless you say otherwise."""  # noqa: E501

    def add(client: Any, out: Any) -> CommandResult:
        # Checked inside the run, so a usage problem comes back as the usual envelope.
        body = _body(
            name=name,
            picture=picture,
            instructions=instructions,
            projects=project,
            max_threads=max_threads,
            self_work=self_work,
            pull_backlog=pull_backlog,
            retry_blocked=retry_blocked,
            approve_own=approve_own,
            confirm_auto_approve=confirm_auto_approve,
            config=config,
        )
        return _listing(client.post("/rem/rems", body))

    backend.run("rem rems add", output, (endpoint, token_file, data_dir), add)


@rems_app.command("edit")
def rems_edit(
    rem: str = typer.Argument(..., help="The Rem's name or id; rem for the default Rem"),
    name: str | None = typer.Option(None, "--name", help="A new name (not for the default Rem)"),
    picture: str | None = _PICTURE,
    instructions: str | None = _FOR,
    project: list[str] | None = _PROJECT,
    max_threads: int | None = _THREADS,
    self_work: str | None = _SELF_WORK,
    pull_backlog: str | None = _PULL,
    retry_blocked: str | None = _RETRY,
    approve_own: str | None = _APPROVE,
    confirm_auto_approve: bool = _CONFIRM,
    config: str | None = _CONFIG,
    fallbacks: str | None = _FALLBACKS,
    stop_fallback: bool = _STOP_FALLBACK,
    output: opts.Output = opts.OutputFormat.json,
    endpoint: opts.EndpointUrl = None,
    token_file: opts.TokenFile = None,
    data_dir: opts.DataDir = None,
) -> None:
    """Change a Rem. Only what you pass changes."""

    def change(client: Any, out: Any) -> CommandResult:
        body = _body(
            name=name,
            picture=picture,
            instructions=instructions,
            projects=project,
            max_threads=max_threads,
            self_work=self_work,
            pull_backlog=pull_backlog,
            retry_blocked=retry_blocked,
            approve_own=approve_own,
            confirm_auto_approve=confirm_auto_approve,
            config=config,
            fallbacks=fallbacks,
        )
        if stop_fallback:
            body["stop_fallback"] = True
        if not body:
            raise CliError("Give something to change", code="usage", exit_code=ExitCode.USAGE)
        identity, revision = find_rem(client, rem)
        return _listing(
            client.patch(f"/rem/rems/{quote(identity, safe='')}", {**body, "revision": revision})
        )

    backend.run("rem rems edit", output, (endpoint, token_file, data_dir), change)


@rems_app.command("remove")
def rems_remove(
    rem: str = typer.Argument(..., help="The Rem's name or id"),
    output: opts.Output = opts.OutputFormat.json,
    endpoint: opts.EndpointUrl = None,
    token_file: opts.TokenFile = None,
    data_dir: opts.DataDir = None,
) -> None:
    """Remove an added Rem. Its open tickets go back to Rem; running work finishes."""

    def drop(client: Any, out: Any) -> CommandResult:
        identity, revision = find_rem(client, rem)
        return _listing(
            client.delete(
                f"/rem/rems/{quote(identity, safe='')}", query={"revision": str(revision)}
            )
        )

    backend.run("rem rems remove", output, (endpoint, token_file, data_dir), drop)
