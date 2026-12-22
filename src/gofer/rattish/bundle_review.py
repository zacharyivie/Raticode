"""What an imported workflow bundle would run, listed before the user imports it.

The import preview unpacks a bundle into a staging folder and compiles its
``workflow.rattish`` there, the way import compiles it in the project. Nothing runs:
the review only reads the compiled IR and lists the steps that reach outside the
workflow, so the user sees them before saying yes:

- commands and scripts (``bash-command``, ``shell-script``, ``python-script``), with the
  names of the environment variables each step sets, and apps ``open-resource`` starts,
- every path a step reads, writes, appends to, moves, deletes, opens or runs a program
  in, and whether it leaves the project it is imported into (``~/.bashrc``,
  ``/etc/...``, ``../x``),
- agent steps and the provider each uses,
- web addresses of ``http-request`` and ``read-web-page`` steps, web addresses
  ``open-resource`` opens, and where a ``notification`` sends outside this computer
  (a webhook, Slack or Teams address, or an email's mail server and recipients),
- Rem steps (``rem-prompt``, and whether it lets Rem act, and ``rem-task``),
- MCP servers ``mcp-tool`` steps call, and whether Rem's MCP server list has them,
- child workflows, and whether they resolve on this computer,
- the number of approval gates.

A child workflow named by ``workflow-path`` is a file in the bundle, so its steps are
listed too, under the step that calls it. A child named by ``workflow-id`` is a
workflow already registered here and isn't walked. A bundle that doesn't compile can't
be imported, so its review only says why; children that don't resolve here are still
named.
"""

from __future__ import annotations

import posixpath
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from gofer.rattish.trigger_approval import MAX_CHILD_DEPTH, is_dynamic

COMMAND_TYPES = frozenset({"bash-command", "shell-script", "python-script"})
WEB_TYPES = frozenset({"http-request", "read-web-page"})
WEBHOOK_CHANNELS = frozenset({"webhook", "slack", "teams"})
REM_TYPES = frozenset({"rem-prompt", "rem-task"})
# Every path field a step resolves with project_path, and what the step does there.
# Optional fields that are left empty are skipped. Keep this in step with the runtime's
# project_path calls (test_every_project_path_field_of_the_runtime_is_reviewed).
FILE_TYPES: dict[str, tuple[tuple[str, str], ...]] = {
    "read-file": (("path", "reads"),),
    "file": (("path", "reads"),),
    "folder": (("path", "reads"),),
    "write-file": (("path", "writes"),),
    "copy-file": (("source_path", "reads"), ("destination_path", "writes")),
    "move-file": (("source_path", "moves away"), ("destination_path", "writes")),
    "delete-file": (("path", "deletes"),),
    "prompt-file": (("template_path", "reads"), ("output_path", "writes")),
    "local-vectorize": (("source_path", "reads"), ("index_path", "writes")),
    "local-search": (("index_path", "reads"),),
    "agent": (("prompt_path", "reads"),),
}
# Steps whose program runs in a folder the step names; "." is the project itself.
WORKING_DIR_TYPES = frozenset({"bash-command", "agent", "common-llm-task", "mcp-tool"})
_UNRESOLVED_CHILD = "RATTISH_CHILD_WORKFLOW_UNRESOLVED"


def review_staged_workflow(staged_root: Path, data_dir: Path) -> dict[str, Any]:
    """Compile the staged bundle's workflow and list what it would run."""
    from gofer.rattish.artifacts import (
        RattishArtifactError,
        compile_rattish_source,
        forget_unregistered_artifacts,
    )
    from gofer.rattish.diagnostics import RattishError
    from gofer.rattish.migration import migrate_source
    from gofer.rattish.workspaces import WORKFLOW_ENTRYPOINT

    review = _Review(staged_root, data_dir)
    try:
        entry = migrate_source(staged_root / WORKFLOW_ENTRYPOINT)
        if not entry.is_file():
            entry = migrate_source(staged_root / "workflow.rad")
        compiled = compile_rattish_source(
            entry.read_text(encoding="utf-8"),
            entry,
            data_dir=data_dir,
            project_root=staged_root,
        )
        review.walk(compiled.ir, (), 0)
    except RattishError as exc:
        review.failed(exc.diagnostics)
    except (OSError, UnicodeError, ValueError, RecursionError, RattishArtifactError) as exc:
        review.error = str(exc) or type(exc).__name__
    finally:
        # Children read by path were cached under their staging paths, which go next.
        forget_unregistered_artifacts(data_dir, staged_root.rglob("*.rattish"))
    return review.to_dict()


class _Review:
    def __init__(self, staged_root: Path, data_dir: Path) -> None:
        self.staged_root = staged_root.resolve()
        self.data_dir = data_dir
        self.error: str | None = None
        self.commands: list[dict[str, Any]] = []
        self.agents: list[dict[str, Any]] = []
        self.web: list[dict[str, Any]] = []
        self.files: list[dict[str, Any]] = []
        self.rem: list[dict[str, Any]] = []
        self.mcp: dict[str, list[str]] = {}
        self.children: list[dict[str, Any]] = []
        self.approval_gates = 0
        self.walked: set[Path] = set()

    def to_dict(self) -> dict[str, Any]:
        servers = self._known_servers() if self.mcp else set()
        return {
            "compiled": self.error is None,
            "error": self.error,
            "commands": self.commands,
            "agents": self.agents,
            "webAddresses": self.web,
            "files": self.files,
            "remSteps": self.rem,
            "mcpServers": [
                {"name": name, "steps": steps, "available": name in servers}
                for name, steps in self.mcp.items()
            ],
            "childWorkflows": self.children,
            "approvalGates": self.approval_gates,
        }

    def failed(self, diagnostics: Sequence[Any]) -> None:
        errors = [item for item in diagnostics if item.severity == "error"]
        first = errors[0] if errors else None
        self.error = (
            f"Line {first.span.start.line}: {first.message}"
            if first is not None
            else "The workflow didn't compile."
        )
        for item in errors:
            if item.code != _UNRESOLVED_CHILD:
                continue
            details = item.details
            workflow_id = details.get("workflow_id")
            path = details.get("workflow_path")
            if details.get("source_kind") == "registry":
                workflow_id = details.get("source")
            elif details.get("source_kind") == "project_path":
                path = details.get("source")
            self.children.append(
                {
                    "step": str(details.get("node") or ""),
                    "workflowId": str(workflow_id) if workflow_id else None,
                    "path": str(path) if path else None,
                    "name": None,
                    "inBundle": False,
                    "resolves": False,
                }
            )

    def walk(self, ir: Mapping[str, Any], via: tuple[str, ...], depth: int) -> None:
        for node in ir.get("nodes") or []:
            ids = (*via, str(node.get("id") or ""))
            step = " › ".join(ids)
            node_type = str(node.get("type") or "")
            configuration = node.get("configuration") or {}
            resolutions = node.get("resolutions") or {}
            if node_type in COMMAND_TYPES:
                self.commands.append(_command(step, node_type, node, configuration))
            elif node_type in WEB_TYPES:
                self.web.append(_web_address(step, node_type, node, configuration))
            elif node_type == "open-resource":
                self.open_resource(step, node, configuration)
            elif node_type == "notification":
                self.notification(step, node, configuration)
            elif node_type in REM_TYPES:
                self.rem.append(_rem_step(step, node_type, node, configuration))
            elif node_type == "approval-gate":
                self.approval_gates += 1
            elif node.get("runtime_handler") == "raticode.mcp_tool":
                self.mcp.setdefault(str(configuration.get("server") or ""), []).append(step)
            elif node_type == "workflow":
                self.child(ids, resolutions.get("workflow"), depth)
            self.files.extend(_files(step, node_type, node, configuration))
            provider = resolutions.get("provider")
            if isinstance(provider, Mapping):
                self.agents.append(_agent(step, node_type, provider, configuration))

    def open_resource(
        self, step: str, node: Mapping[str, Any], configuration: Mapping[str, Any]
    ) -> None:
        """An app it starts is a command; a web address it opens is a web address.

        An ``auto`` target filled in when the step runs may turn out to be a web
        address, so it is listed as one.
        """
        target = str(configuration.get("target") or "")
        resource_type = str(configuration.get("resource_type") or "auto").lower()
        dynamic = is_dynamic(node, "target")
        if resource_type == "app":
            self.commands.append(
                {
                    "step": step,
                    "type": "open-resource",
                    "command": target,
                    "args": [str(item) for item in configuration.get("args") or []],
                    "dynamic": dynamic,
                }
            )
        elif resource_type == "url" or (resource_type == "auto" and ("://" in target or dynamic)):
            self.web.append(_web_address(step, "open-resource", node, configuration, "target"))

    def notification(
        self, step: str, node: Mapping[str, Any], configuration: Mapping[str, Any]
    ) -> None:
        """Notifications that leave this computer; desktop and phone ones don't.

        A channel bound to another step's output is only known when the step runs, so
        it is listed with whatever web address the step has.
        """
        channel: str | None = str(configuration.get("channel") or "").lower()
        if is_dynamic(node, "channel"):
            channel = None
        if channel is None or channel in WEBHOOK_CHANNELS:
            entry = _web_address(step, "notification", node, configuration, "webhook_url")
            entry["dynamic"] = entry["dynamic"] or channel is None
        elif channel == "email":
            dynamic = is_dynamic(node, "smtp_host")
            recipients = [str(item) for item in configuration.get("email_to") or []]
            entry = {
                "step": step,
                "type": "notification",
                "url": None,
                "host": None if dynamic else _host(configuration.get("smtp_host")),
                "emailTo": recipients,
                "dynamic": dynamic
                or is_dynamic(node, "email_to")
                or any("{{" in item for item in recipients),
            }
        else:
            return
        entry["channel"] = channel
        self.web.append(entry)

    def child(self, ids: tuple[str, ...], resolution: Any, depth: int) -> None:
        from gofer.rattish.project_paths import project_path

        if not isinstance(resolution, Mapping):
            return
        entry: dict[str, Any] = {
            "step": " › ".join(ids),
            "workflowId": str(resolution.get("workflow_id") or "") or None,
            "path": None,
            "name": None,
            "inBundle": False,
            "resolves": True,
        }
        self.children.append(entry)
        source = str(resolution.get("source") or "")
        if resolution.get("source_kind") == "registry":
            entry["name"] = self._registered_name(source)
            return
        child_path = project_path(self.staged_root, source).resolve()
        entry["inBundle"] = self.staged_root in child_path.parents
        entry["path"] = (
            child_path.relative_to(self.staged_root).as_posix() if entry["inBundle"] else source
        )
        if depth < MAX_CHILD_DEPTH and child_path not in self.walked:
            # Two steps can call one child: its steps are listed under the first.
            self.walked.add(child_path)
            child_ir = self._compile_child(child_path)
            if child_ir is not None:
                self.walk(child_ir, ids, depth + 1)

    def _compile_child(self, path: Path) -> Mapping[str, Any] | None:
        from gofer.rattish.artifacts import RattishArtifactError, compile_rattish_source
        from gofer.rattish.diagnostics import RattishError

        try:
            return compile_rattish_source(
                path.read_text(encoding="utf-8"),
                path,
                data_dir=self.data_dir,
                project_root=self.staged_root,
            ).ir
        except (OSError, UnicodeError, ValueError, RattishArtifactError, RattishError):
            # The parent compiled with it, so this only fails if the file changed since.
            return None

    def _registered_name(self, workflow_id: str) -> str | None:
        from gofer.rattish.workspaces import RattishWorkspaceError, find_registered_workflow

        try:
            return find_registered_workflow(workflow_id, registry_dir=self.data_dir).name
        except (OSError, ValueError, RattishWorkspaceError):
            return None

    def _known_servers(self) -> set[str]:
        from gofer.core import rem_library

        try:
            return {server.name for server in rem_library.load_library(self.data_dir).mcpServers}
        except (OSError, ValueError):
            return set()


def _command(
    step: str, node_type: str, node: Mapping[str, Any], configuration: Mapping[str, Any]
) -> dict[str, Any]:
    # A variable such as BASH_ENV or PATH changes what the command runs, so the names
    # it sets are listed with it.
    env = configuration.get("env")
    env_names = sorted(str(name) for name in env) if isinstance(env, Mapping) else []
    if node_type == "bash-command":
        return {
            "step": step,
            "type": node_type,
            "command": str(configuration.get("command") or ""),
            "env": env_names,
            "dynamic": is_dynamic(node, "command"),
        }
    dynamic = is_dynamic(node, "script_path")
    return {
        "step": step,
        "type": node_type,
        "script": None if dynamic else str(configuration.get("script_path") or ""),
        "args": [str(item) for item in configuration.get("args") or []],
        "env": env_names,
        "dynamic": dynamic,
    }


def _files(
    step: str, node_type: str, node: Mapping[str, Any], configuration: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """One entry per path a step touches, with what it does there."""
    fields = list(FILE_TYPES.get(node_type, ()))
    if node_type in WORKING_DIR_TYPES:
        fields.append(("working_dir", "runs in"))
    entries = [
        entry
        for field_name, action in fields
        if (entry := _file_entry(step, node_type, node, configuration, field_name, action))
    ]
    if node_type == "agent":
        # Extra files and folders the agent step hands its provider to read.
        entries += [
            _path_entry(step, node_type, "reads", str(path), dynamic=_braced(path))
            for path in configuration.get("extra_paths") or []
            if str(path)
        ]
    elif node_type == "loop":
        source = configuration.get("source")
        if isinstance(source, Mapping) and source.get("type") in {"directory", "tabular"}:
            path = str(source.get("path") or "")
            dynamic = _braced(path) or is_dynamic(node, "source")
            if path or dynamic:
                entries.append(_path_entry(step, node_type, "reads", path, dynamic=dynamic))
    elif node_type == "open-resource":
        # A file or folder it hands to the system's app; web addresses and apps are
        # listed in their own groups.
        target = str(configuration.get("target") or "")
        kind = str(configuration.get("resource_type") or "auto").lower()
        dynamic = is_dynamic(node, "target")
        if kind in {"file", "folder"} or (kind == "auto" and "://" not in target and not dynamic):
            entries.append(_path_entry(step, node_type, "opens", target, dynamic=dynamic))
    return entries


def _file_entry(
    step: str,
    node_type: str,
    node: Mapping[str, Any],
    configuration: Mapping[str, Any],
    field_name: str,
    action: str,
) -> dict[str, Any] | None:
    if node_type == "write-file" and action == "writes" and configuration.get("append") is True:
        action = "appends to"
    dynamic = is_dynamic(node, field_name)
    path = str(configuration.get(field_name) or "")
    if not dynamic and (not path or (action == "runs in" and path.strip() in {".", "./"})):
        return None
    return _path_entry(step, node_type, action, path, dynamic=dynamic)


def _path_entry(
    step: str, node_type: str, action: str, path: str, *, dynamic: bool
) -> dict[str, Any]:
    shown = None if dynamic else path or None
    return {
        "step": step,
        "type": node_type,
        "action": action,
        "path": shown,
        "outsideProject": shown is not None and _outside_project(shown),
        "dynamic": dynamic,
    }


def _braced(value: Any) -> bool:
    return isinstance(value, str) and ("{{" in value or "}}" in value)


def _outside_project(path: str) -> bool:
    """Whether a file step's path leaves the project it runs in.

    The runtime reads it with project_path: ``~`` expands, an absolute path stays as it
    is and ``..`` climbs out, so any of those reach files outside the project.
    """
    text = path.strip().replace("\\", "/")
    if text.startswith(("~", "/")) or (len(text) > 1 and text[1] == ":"):
        return True
    return posixpath.normpath(text).split("/")[0] == ".."


def _web_address(
    step: str,
    node_type: str,
    node: Mapping[str, Any],
    configuration: Mapping[str, Any],
    field_name: str = "url",
) -> dict[str, Any]:
    """A step's web address, or None for each part that is only known when it runs."""
    binding = field_name.replace("_", "-")
    bound = any(item.get("name") == binding for item in node.get("bindings") or [])
    url = None if bound else str(configuration.get(field_name) or "") or None
    host = None
    if url is not None:
        try:
            host = urlsplit(url).hostname
        except ValueError:
            host = None
    entry: dict[str, Any] = {
        "step": step,
        "type": node_type,
        "url": url,
        "host": _host(host),
        "dynamic": is_dynamic(node, field_name),
    }
    if node_type == "http-request":
        entry["method"] = str(configuration.get("method") or "GET")
    return entry


def _agent(
    step: str,
    node_type: str,
    provider: Mapping[str, Any],
    configuration: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "step": step,
        "type": node_type,
        "provider": str(provider.get("provider_id") or configuration.get("provider") or ""),
        "model": provider.get("model") or None,
        "sandbox": configuration.get("sandbox"),
        "mcpServers": [str(item) for item in configuration.get("mcp_servers") or []],
    }


def _host(value: Any) -> str | None:
    """A host name, or None when it is empty or only known when the step runs."""
    host = str(value or "")
    if not host or "{" in host or "}" in host:
        return None
    return host


def _rem_step(
    step: str, node_type: str, node: Mapping[str, Any], configuration: Mapping[str, Any]
) -> dict[str, Any]:
    if node_type == "rem-prompt":
        return {
            "step": step,
            "type": node_type,
            "prompt": str(configuration.get("prompt") or ""),
            "allowActions": configuration.get("allow_actions") is True,
            "dynamic": is_dynamic(node, "prompt"),
        }
    return {
        "step": step,
        "type": node_type,
        "taskId": str(configuration.get("task_id") or ""),
    }
