"""Compact, provider-neutral task and resource context."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import sys
import threading
import tomllib
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from gofer.core.provider_profiles import is_loopback_base_url

logger = logging.getLogger(__name__)


class SkillReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=4096)
    enabled: bool = True


MAX_MCP_SECRETS = 20
# The names Raticode's workflow secrets take (gofer.rattish.workflow_secrets).
_SECRET_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,127}")
# A header name is an HTTP token (RFC 9110).
_HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,128}")
_VARIABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
# A local server's secret variable is set in the provider's own process too (Codex
# passes it on by name), so it can't replace one that process or Raticode relies on.
_RESERVED_VARIABLES = frozenset(
    {
        "HOME", "LANG", "LANGUAGE", "LOGNAME", "NODE_OPTIONS", "PATH", "PWD", "PYTHONHOME",
        "PYTHONPATH", "SHELL", "TEMP", "TERM", "TMP", "TMPDIR", "USER", "USERPROFILE",
    }
)  # fmt: skip
_RESERVED_VARIABLE_PREFIXES = (
    "CLAUDE_", "CODEX_", "CURSOR_", "DYLD_", "GOFER_", "LC_", "LD_", "RATICODE_", "XDG_",
)  # fmt: skip
# A Codex turn passes every local server's secret variables in Codex's own environment
# (codex_mcp_env), so they also reach Codex and each command it runs. These say where
# Codex and those commands send requests, which certificates they trust, how git and
# shells start, where packages come from and which model account Codex uses. Claude
# Code, Cursor and Copilot hand each server its own variables, so only a Codex turn
# leaves out a server that names one (gofer.core.mcp_secrets).
_CODEX_SHARED_VARIABLES = frozenset(
    {
        "ALL_PROXY", "BASHOPTS", "BASH_ENV", "CDPATH", "CURL_CA_BUNDLE", "EDITOR", "ENV",
        "FTP_PROXY", "HTTPS_PROXY", "HTTP_PROXY", "IFS", "NODE_EXTRA_CA_CERTS", "NODE_PATH",
        "NODE_TLS_REJECT_UNAUTHORIZED", "NO_PROXY", "PAGER", "PERL5LIB", "PERL5OPT",
        "PROMPT_COMMAND", "PS4", "PYTHONSTARTUP", "REQUESTS_CA_BUNDLE", "RUBYLIB", "RUBYOPT",
        "SHELLOPTS", "SSLKEYLOGFILE", "SSL_CERT_DIR", "SSL_CERT_FILE", "VISUAL", "ZDOTDIR",
    }
)  # fmt: skip
_CODEX_SHARED_PREFIXES = (
    "ANTHROPIC_", "AZURE_OPENAI_", "GIT_", "NPM_CONFIG_", "OPENAI_", "PIP_", "UV_",
)  # fmt: skip


def shared_with_codex(name: str) -> bool:
    """Whether a local server's secret variable ``name`` would also change how Codex, or
    a command it runs, connects, trusts certificates, starts a shell or git, installs
    packages or signs in. Case doesn't matter: curl and git read lower-case proxies too."""
    upper = name.upper()
    return upper in _CODEX_SHARED_VARIABLES or upper.startswith(_CODEX_SHARED_PREFIXES)


def _secret_name(value: str) -> str:
    if not _SECRET_NAME.fullmatch(value):
        raise ValueError(
            f"{value!r} isn't a workflow secret name: it starts with a letter or underscore "
            "and uses only letters, digits, _, . and -, such as SEARCH_KEY"
        )
    return value


class McpSecretHeader(BaseModel):
    """An HTTP header whose value is a saved workflow secret, named, never stored here."""

    model_config = ConfigDict(extra="forbid")
    header: str
    secret: str

    @field_validator("header")
    @classmethod
    def header_name(cls, value: str) -> str:
        if not _HEADER_NAME.fullmatch(value):
            raise ValueError(f"{value!r} isn't a header name, such as X-Api-Key")
        return value

    @field_validator("secret")
    @classmethod
    def secret_name(cls, value: str) -> str:
        return _secret_name(value)


class McpSecretVariable(BaseModel):
    """A local server's environment variable whose value is a saved workflow secret."""

    model_config = ConfigDict(extra="forbid")
    name: str
    secret: str

    @field_validator("name")
    @classmethod
    def variable_name(cls, value: str) -> str:
        if not _VARIABLE_NAME.fullmatch(value):
            raise ValueError(
                f"{value!r} isn't an environment variable name: use letters, digits and "
                "underscores, not starting with a digit"
            )
        upper = value.upper()
        if upper in _RESERVED_VARIABLES or upper.startswith(_RESERVED_VARIABLE_PREFIXES):
            raise ValueError(
                f"{value} is a variable the provider or Raticode itself uses; name the one "
                "the server reads its key from"
            )
        return value

    @field_validator("secret")
    @classmethod
    def secret_name(cls, value: str) -> str:
        return _secret_name(value)


SECRET_HEADERS_NEED_HTTPS = (
    "A server that takes a key from a workflow secret needs an https:// address unless it "
    "runs on this computer"
)


def secret_headers_allowed(url: str) -> bool:
    """Whether a server at ``url`` may get a workflow secret in a header.

    Over plain http:// the key would cross the network readable by anyone on the way,
    so only https:// or a server on this computer qualifies.
    """
    try:
        scheme = urlsplit(url).scheme.lower()
    except ValueError:
        return False
    return scheme == "https" or (scheme == "http" and is_loopback_base_url(url))


class McpReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")
    type: Literal["http", "stdio"] = "http"
    url: str = Field(default="", max_length=2048)
    command: str = Field(default="", max_length=4096)
    args: list[str] = Field(default_factory=list, max_length=100)
    enabled: bool = True
    # Resolve the definition from the Rem resource library when the turn starts.
    library: bool = False
    # Keys from saved workflow secrets: headers for an HTTP server, environment variables
    # for a local one. Only names are kept; a turn reads the values when it starts
    # (gofer.core.mcp_secrets) and holds them in _secret_values, which is never saved.
    secretHeaders: list[McpSecretHeader] = Field(default_factory=list, max_length=MAX_MCP_SECRETS)
    secretEnv: list[McpSecretVariable] = Field(default_factory=list, max_length=MAX_MCP_SECRETS)
    _secret_values: dict[str, str] = PrivateAttr(default_factory=dict)
    # The folder an unattended Codex turn starts this local server in, as its cwd
    # (gofer.core.mcp_start); never saved. Other providers get a launcher instead.
    _start_folder: str = PrivateAttr(default="")

    @property
    def secret_names(self) -> list[tuple[str, str]]:
        """(header or variable name, workflow secret name) pairs."""
        return [(item.header, item.secret) for item in self.secretHeaders] + [
            (item.name, item.secret) for item in self.secretEnv
        ]

    def with_secret_values(self, values: dict[str, str]) -> McpReference:
        """A copy carrying this turn's secret values, keyed by header or variable name."""
        copy = self.model_copy()
        copy._secret_values = dict(values)
        return copy

    def with_start_folder(self, folder: str) -> McpReference:
        """A copy that Codex starts in ``folder`` (its ``cwd`` field)."""
        copy = self.model_copy()
        copy._start_folder = folder
        return copy

    @property
    def start_folder(self) -> str:
        return self._start_folder

    def secret_headers(self) -> dict[str, str]:
        """Header values read for this turn; empty until with_secret_values."""
        return {
            item.header: self._secret_values[item.header]
            for item in self.secretHeaders
            if item.header in self._secret_values
        }

    def secret_env(self) -> dict[str, str]:
        """Variable values read for this turn; empty until with_secret_values."""
        return {
            item.name: self._secret_values[item.name]
            for item in self.secretEnv
            if item.name in self._secret_values
        }

    @model_validator(mode="after")
    def validate_connection(self) -> McpReference:
        if self.secretHeaders and self.type != "http":
            raise ValueError("Only an HTTP server takes secret headers")
        if self.secretEnv and self.type != "stdio":
            raise ValueError("Only a local program server takes secret environment variables")
        headers = [item.header.lower() for item in self.secretHeaders]
        if len(headers) != len(set(headers)):
            raise ValueError("Name each secret header once")
        variables = [item.name for item in self.secretEnv]
        if len(variables) != len(set(variables)):
            raise ValueError("Name each secret environment variable once")
        if self.type == "stdio":
            if not self.command.strip():
                raise ValueError("Enter an executable for the stdio server")
        else:
            endpoint = urlsplit(self.url)
            if (
                endpoint.scheme not in {"http", "https"}
                or not endpoint.hostname
                or endpoint.username
                or endpoint.password
                or endpoint.fragment
            ):
                raise ValueError("Use an HTTP endpoint without credentials or fragments")
            if self.secretHeaders and not secret_headers_allowed(self.url):
                raise ValueError(SECRET_HEADERS_NEED_HTTPS)
        return self


class AgentResources(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Defaults match the desktop menu so a partial selection runs as displayed.
    shell: bool = True
    web: bool = True
    agents: bool = True
    browser: bool = False
    # RT Computer Use (Feature Preview): the screen, mouse and keyboard, through
    # Raticode's own MCP server (gofer.ui.computer_tools). Ignored while the preview is off.
    computer: bool = False
    skills: list[SkillReference] = Field(default_factory=list, max_length=100)
    mcpServers: list[McpReference] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def unique_mcp_names(self) -> AgentResources:
        names = [server.name for server in self.mcpServers]
        if len(names) != len(set(names)):
            raise ValueError("MCP server names must be unique")
        return self

    @classmethod
    def none(cls) -> AgentResources:
        """No built-in tools, for narrow provider calls such as drafting or review."""
        return cls(shell=False, web=False, agents=False, browser=False, computer=False)


BROWSER_MCP_NAME = "browser"
# Pinned so a browser turn never resolves an unreviewed package release.
BROWSER_MCP_PACKAGE = "@playwright/mcp@0.0.83"
# Keep in sync with settings.browser.agentBrowser in frontend/src/lib/settings.js.
BrowserTarget = Literal["raticode", "external", "external-headless"]
BROWSER_TARGETS: tuple[BrowserTarget, ...] = ("raticode", "external", "external-headless")


def with_browser(
    resources: AgentResources,
    target: BrowserTarget = "external-headless",
    *,
    raticode_server: McpReference | None = None,
) -> AgentResources:
    """Back the Browser switch with one browser MCP server for every provider.

    Raticode's own tabs need a server supplied by the desktop app. External
    browsers use Playwright, either in a visible window or headless.
    """
    if not resources.browser or any(
        server.name == BROWSER_MCP_NAME and server.enabled for server in resources.mcpServers
    ):
        return resources
    if target == "raticode":
        if raticode_server is None:
            raise ValueError(
                "Raticode's browser needs the Raticode desktop app. Open it, or choose an "
                "external browser in Settings > Browser."
            )
        server = raticode_server.model_copy(update={"name": BROWSER_MCP_NAME, "enabled": True})
    else:
        npx = shutil.which("npx")
        if npx is None:
            raise ValueError("Browser automation needs Node.js. Install it or turn Browser off.")
        server = McpReference(
            name=BROWSER_MCP_NAME,
            type="stdio",
            command=npx,
            args=[
                "-y",
                BROWSER_MCP_PACKAGE,
                *(["--headless"] if target == "external-headless" else []),
                "--isolated",
                *playwright_browser_args(),
            ],
        )
    servers = [item for item in resources.mcpServers if item.name != BROWSER_MCP_NAME]
    servers.append(server)
    return resources.model_copy(update={"mcpServers": servers})


COMPUTER_MCP_NAME = "computer"


def with_computer(resources: AgentResources, server: McpReference) -> AgentResources:
    """Back the Computer switch with Raticode's one computer MCP server, for every provider.

    It replaces any server the user named the same, so the switch always means
    Raticode's gated tools.
    """
    if not resources.computer:
        return resources
    servers = [item for item in resources.mcpServers if item.name != COMPUTER_MCP_NAME]
    servers.append(server.model_copy(update={"name": COMPUTER_MCP_NAME, "enabled": True}))
    return resources.model_copy(update={"mcpServers": servers})


def playwright_browser_args() -> list[str]:
    """Choose a Chromium browser that is installed.

    Playwright defaults to Google Chrome and fails when only another browser
    is present. Prefer Chrome, then Edge, then any other Chromium executable,
    including one Playwright downloaded earlier. Otherwise ask for Playwright's
    own Chromium so its error names the install command.
    """
    if _installed(_CHROME_COMMANDS, _platform_paths(_CHROME_PATHS)):
        return []
    if _installed(_EDGE_COMMANDS, _platform_paths(_EDGE_PATHS)):
        return ["--browser=msedge"]
    executable = _installed(_CHROMIUM_COMMANDS, _platform_paths(_CHROMIUM_PATHS))
    executable = executable or _cached_playwright_chromium()
    if executable:
        return ["--browser=chromium", f"--executable-path={executable}"]
    return ["--browser=chromium"]


# Playwright looks for its Chrome and Edge channels at these locations.
_CHROME_COMMANDS = ("google-chrome", "google-chrome-stable")
_CHROME_PATHS = {
    "linux": ["/opt/google/chrome/chrome"],
    "darwin": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
    "win32": [
        "{PROGRAMFILES}/Google/Chrome/Application/chrome.exe",
        "{PROGRAMFILES(X86)}/Google/Chrome/Application/chrome.exe",
        "{LOCALAPPDATA}/Google/Chrome/Application/chrome.exe",
    ],
}
_EDGE_COMMANDS = ("microsoft-edge", "microsoft-edge-stable")
_EDGE_PATHS = {
    "linux": ["/opt/microsoft/msedge/msedge"],
    "darwin": ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"],
    "win32": [
        "{PROGRAMFILES(X86)}/Microsoft/Edge/Application/msedge.exe",
        "{PROGRAMFILES}/Microsoft/Edge/Application/msedge.exe",
    ],
}
_CHROMIUM_COMMANDS = ("chromium", "chromium-browser", "brave", "brave-browser")
_CHROMIUM_PATHS = {
    "darwin": [
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    ],
}
_PLAYWRIGHT_CHROMIUM_EXECUTABLES = (
    "chrome-linux64/chrome",
    "chrome-linux/chrome",
    "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
    "chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
    "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
    "chrome-win64/chrome.exe",
    "chrome-win/chrome.exe",
)


def _platform_paths(paths: dict[str, list[str]]) -> list[Path]:
    key = "linux" if sys.platform.startswith("linux") else sys.platform
    resolved = []
    for template in paths.get(key, []):
        variable = template[1 : template.index("}")] if template.startswith("{") else ""
        if variable:
            base = os.environ.get(variable)
            if not base:
                continue
            template = base + template[len(variable) + 2 :]
        resolved.append(Path(template))
    return resolved


def _installed(commands: tuple[str, ...], paths: list[Path]) -> str:
    for command in commands:
        found = shutil.which(command)
        if found:
            return found
    return next((str(path) for path in paths if path.is_file()), "")


def _cached_playwright_chromium() -> str:
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    if configured and configured != "0":
        root = Path(configured)
    elif sys.platform == "darwin":
        root = Path.home() / "Library/Caches/ms-playwright"
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ms-playwright"
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "ms-playwright"
    builds = []
    for folder in root.glob("chromium-*"):
        revision = folder.name.removeprefix("chromium-")
        if revision.isdigit():
            builds.append((int(revision), folder))
    # The newest build is closest to what the pinned Playwright expects.
    for _revision, folder in sorted(builds, reverse=True):
        for relative in _PLAYWRIGHT_CHROMIUM_EXECUTABLES:
            if (folder / relative).is_file():
                return str(folder / relative)
    return ""


def resource_index(resources: AgentResources) -> str:
    """Index files, never inject their implementation or MCP connection details."""
    from gofer.core.rem_library import skill_header

    entries: list[dict[str, str]] = []
    for skill in resources.skills:
        if skill.enabled:
            path = Path(skill.path).expanduser()
            if path.name != "SKILL.md":
                path = path / "SKILL.md"
            # The description tells the model when the skill is worth reading.
            header = skill_header(path.parent)
            entry = {"kind": "skill", "name": header.get("name") or path.parent.name}
            if header.get("description"):
                entry["description"] = header["description"]
            entries.append({**entry, "path": str(path)})
    for server in resources.mcpServers:
        if server.enabled:
            entries.append({"kind": "mcp", "name": server.name})
    return json.dumps(entries, ensure_ascii=False)


# Raticode's own tool servers (gofer.ui.tool_server) authorize each turn with a token,
# either as the URL path or as a Bearer header. They record their loopback host here
# so command builders can tell their URLs from user-configured MCP servers.
_tool_server_hosts: set[str] = set()
_tool_server_lock = threading.Lock()
# Codex reads each Raticode server's token from one of these variables, set only
# in that Codex process's environment, so no token reaches its command line.
CODEX_MCP_TOKEN_ENV_PREFIX = "RATICODE_MCP_TOKEN_"
# Likewise each secret header value (McpReference.secretHeaders).
CODEX_MCP_SECRET_ENV_PREFIX = "RATICODE_MCP_SECRET_"


def add_tool_server_host(host: str) -> None:
    with _tool_server_lock:
        _tool_server_hosts.add(host)


def remove_tool_server_host(host: str) -> None:
    with _tool_server_lock:
        _tool_server_hosts.discard(host)


def split_tool_server_url(url: str) -> tuple[str, str] | None:
    """Split a live Raticode tool-server URL into its tokenless base URL and token."""
    endpoint = urlsplit(url)
    token = endpoint.path.removeprefix("/")
    if (
        endpoint.scheme != "http"
        or endpoint.query
        or endpoint.fragment
        or not token
        or "/" in token
    ):
        return None
    with _tool_server_lock:
        if endpoint.netloc not in _tool_server_hosts:
            return None
    return f"http://{endpoint.netloc}/", token


def _codex_bearer_servers(resources: AgentResources) -> dict[str, tuple[str, str, str]]:
    """Map enabled Raticode tool servers to (base URL, token variable, token)."""
    servers: dict[str, tuple[str, str, str]] = {}
    for server in resources.mcpServers:
        if not server.enabled or server.type != "http" or server.name in servers:
            continue
        split = split_tool_server_url(server.url)
        if split is not None:
            variable = f"{CODEX_MCP_TOKEN_ENV_PREFIX}{len(servers) + 1}"
            servers[server.name] = (split[0], variable, split[1])
    return servers


def _codex_secret_headers(resources: AgentResources) -> dict[str, dict[str, tuple[str, str]]]:
    """Map enabled HTTP servers' secret headers to (variable, value), by server name."""
    servers: dict[str, dict[str, tuple[str, str]]] = {}
    count = 0
    for server in resources.mcpServers:
        if not server.enabled or server.type != "http" or server.name in servers:
            continue
        headers = {}
        for header, value in server.secret_headers().items():
            count += 1
            headers[header] = (f"{CODEX_MCP_SECRET_ENV_PREFIX}{count}", value)
        if headers:
            servers[server.name] = headers
    return servers


def codex_mcp_env(resources: AgentResources | None) -> dict[str, str]:
    """The variables a Codex process whose arguments came from resource_cli_args reads:
    Raticode's tool tokens, secret header values and local servers' secret variables."""
    if resources is None:
        return {}
    env = {variable: token for _, variable, token in _codex_bearer_servers(resources).values()}
    for headers in _codex_secret_headers(resources).values():
        env.update(dict(headers.values()))
    for server in resources.mcpServers:
        if server.enabled and server.type == "stdio":
            env.update(server.secret_env())
    return env


def prompt_envelope(*, instructions: str, context: str, request: str) -> str:
    # JSON quoting keeps embedded delimiters and role labels inside their data fields.
    return (
        instructions.strip()
        + "\n\n"
        + json.dumps(
            {"context": context, "request": request},
            ensure_ascii=False,
            indent=2,
        )
    )


def resource_cli_args(
    provider: str,
    resources: AgentResources,
    working_dir: Path | None = None,
    *,
    read_only: bool = False,
    codex_home: Path | None = None,
) -> list[str]:
    """Provider arguments for the thread's tools. ``codex_home`` is the CODEX_HOME the
    Codex turn runs with (a Codex account's folder), whose MCP servers it switches off."""
    if provider == "codex":
        args = [
            "-c",
            f"features.shell_tool={str(resources.shell).lower()}",
            "-c",
            f"web_search={json.dumps('live' if resources.web else 'disabled')}",
            "-c",
            f"features.multi_agent={str(resources.agents).lower()}",
            # Pin Codex features that the menu does not offer, so its own
            # defaults cannot add tools the thread never selected. Browser
            # automation comes from the shared Playwright MCP server instead.
            "-c",
            "features.apps=false",
            "-c",
            "features.browser_use=false",
            "-c",
            "features.computer_use=false",
            "-c",
            "features.image_generation=false",
            # Viewing images is part of reading files. Codex 0.156 took this as
            # features.view_image or tools.view_image; 0.177 refuses the tools. key.
            "-c",
            "features.view_image=true",
        ]
        if resources.skills:
            skills = ", ".join(
                "{path="
                + json.dumps(str(Path(item.path).expanduser()))
                + ",enabled="
                + str(item.enabled).lower()
                + "}"
                for item in resources.skills
            )
            args += ["-c", f"skills.config=[{skills}]"]
        inherited = _codex_mcp_names(working_dir, codex_home)
        # Codex splits CLI keys on dots without parsing TOML key quoting.
        # Put dotted names inside one TOML value. Multiple root overrides would
        # replace earlier CLI overrides and leave some inherited servers enabled.
        if any("." in name for name in inherited):
            disabled = ",".join(json.dumps(name) + "={enabled=false}" for name in inherited)
            args += ["-c", "mcp_servers={" + disabled + "}"]
        else:
            for name in inherited:
                args += ["-c", f"mcp_servers.{name}.enabled=false"]
        server_names = codex_mcp_server_names(resources, working_dir, codex_home)
        # Any account on the computer can read a process's command line, so Raticode's
        # tool servers get a tokenless URL and Codex sends the token as a Bearer header.
        bearer = _codex_bearer_servers(resources)
        # Secret values likewise reach Codex only through its environment, by name.
        secret_headers = _codex_secret_headers(resources)
        for server in resources.mcpServers:
            # A fresh name prevents Codex from merging inherited transport or credentials.
            fields = [f"enabled={str(server.enabled).lower()}"]
            if server.type == "stdio":
                fields += [
                    f"command={json.dumps(server.command)}",
                    f"args={json.dumps(server.args)}",
                ]
                if server.start_folder:
                    fields += [f"cwd={json.dumps(server.start_folder)}"]
                if server.name == COMPUTER_MCP_NAME and resources.computer:
                    # Codex's non-interactive runs cancel MCP calls that would need its
                    # approval. RT Computer Use asks the user on the desktop itself.
                    fields += ['default_tools_approval_mode="approve"']
                env_vars = (
                    ["RATICODE_REPORT_PDF_URL", "RATICODE_REPORT_PDF_TOKEN"]
                    if server.name in {"reports", "second_brain"}
                    else []
                )
                if server.enabled:
                    env_vars += list(server.secret_env())
                if env_vars:
                    fields += [f"env_vars={json.dumps(env_vars, separators=(',', ':'))}"]
            elif server.name in secret_headers:
                fields += [
                    f"url={json.dumps(server.url)}",
                    "env_http_headers={"
                    + ",".join(
                        f"{json.dumps(header)}={json.dumps(variable)}"
                        for header, (variable, _value) in secret_headers[server.name].items()
                    )
                    + "}",
                ]
            elif server.name in bearer:
                base_url, variable, _token = bearer[server.name]
                fields += [
                    f"url={json.dumps(base_url)}",
                    f"bearer_token_env_var={json.dumps(variable)}",
                ]
            else:
                # A disabled Raticode server still keeps its token off the command line.
                split = split_tool_server_url(server.url)
                fields += [f"url={json.dumps(split[0] if split else server.url)}"]
            args += ["-c", f"mcp_servers.{server_names[server.name]}={{" + ",".join(fields) + "}"]
        # Codex keeps every variable in its environment by default, KEY, SECRET and TOKEN
        # names too, so its shell commands would see these. MCP servers get only the ones
        # they name, whatever this filter says.
        for variable in sorted(codex_mcp_env(resources)):
            args += ["-c", f'shell_environment_policy.filters.{variable}="exclude"']
        return args
    if provider == "claude_code":
        tools = claude_native_tools(resources, read_only=read_only)
        # Secret values go in the inline configuration, which chat._private_mcp_config
        # moves into a file only this account can read before Claude Code starts.
        servers: dict[str, Any] = {}
        for item in resources.mcpServers:
            if not item.enabled:
                continue
            entry: dict[str, Any] = (
                {"type": "stdio", "command": item.command, "args": item.args}
                if item.type == "stdio"
                else {"type": "http", "url": item.url}
            )
            if item.secret_headers():
                entry["headers"] = item.secret_headers()
            if item.secret_env():
                entry["env"] = item.secret_env()
            servers[item.name] = entry
        # Explicit MCP configuration prevents ambient servers leaking between threads.
        return [
            "--tools",
            ",".join(tools),
            "--strict-mcp-config",
            "--mcp-config",
            json.dumps({"mcpServers": servers}),
        ]
    raise ValueError(f"Resource configuration is unsupported by provider '{provider}'")


def claude_native_tools(resources: AgentResources, *, read_only: bool = False) -> list[str]:
    # Notebook edits and language-server queries ride along with file access.
    tools = ["Read", "Glob", "Grep", "LSP"]
    if not read_only:
        tools[1:1] = ["Edit", "Write", "NotebookEdit"]
    if resources.shell:
        tools.append("Bash")
    if resources.web:
        tools += ["WebFetch", "WebSearch"]
    if resources.agents:
        tools.append("Agent")
    return tools


def codex_mcp_server_names(
    resources: AgentResources, working_dir: Path | None = None, codex_home: Path | None = None
) -> dict[str, str]:
    """Map selected servers to invocation names free of inherited configuration."""
    found, complete = _read_codex_mcp_names(working_dir, codex_home)
    inherited = set(found)
    if not complete:
        # A file Raticode couldn't read may name any server, so no selected name is safe.
        inherited |= {server.name for server in resources.mcpServers}
    occupied = inherited | {server.name for server in resources.mcpServers}
    names: dict[str, str] = {}
    for server in resources.mcpServers:
        if server.name in names:
            continue
        name = server.name
        if name in inherited:
            suffix = 1
            while True:
                name = f"raticode_{server.name[:40]}_{suffix}"
                if name not in occupied:
                    break
                suffix += 1
        occupied.add(name)
        names[server.name] = name
    return names


def _codex_mcp_names(working_dir: Path | None, codex_home: Path | None = None) -> list[str]:
    """Disable inherited MCP entries before applying the thread's explicit selection.

    ``codex_home`` is the folder the turn's Codex reads its config from: a Codex
    account's own folder, else Raticode's own CODEX_HOME.
    """
    return _read_codex_mcp_names(working_dir, codex_home, strict=True)[0]


_CODEX_CONFIG_MAX_BYTES = 2 * 1024 * 1024
_codex_config_logged: set[str] = set()


class CodexConfigUnchecked(ValueError):
    """A Codex config file Codex itself may still load, too large to check here.

    Its MCP servers can't be named, so they can't be turned off for the turn.
    """


def _read_codex_mcp_names(
    working_dir: Path | None, codex_home: Path | None = None, *, strict: bool = False
) -> tuple[list[str], bool]:
    """Return the MCP server names Codex's config files define, and whether all were read.

    A file that isn't a TOML table with an ``mcp_servers`` table (malformed, not UTF-8,
    nested too deeply, not a regular file, over 2 MiB, or ``mcp_servers`` of another
    type) makes the answer
    incomplete instead of raising, so callers can pick names no file could hold.

    ``strict`` is for turning inherited servers off: a file over 2 MiB may still be valid
    TOML that Codex loads, with servers nobody turned off, so it raises
    CodexConfigUnchecked and the turn doesn't start. (A file too deeply nested for
    tomllib is past Codex's own TOML nesting limit too, so Codex doesn't load it.)
    """
    codex_dir = codex_home or Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    configs = [codex_dir / "config.toml", Path("/etc/codex/config.toml")]
    if working_dir:
        configs += [
            parent / ".codex" / "config.toml" for parent in [working_dir, *working_dir.parents]
        ]
    names: set[str] = set()
    complete = True
    for config in configs:
        try:
            servers = _codex_config_servers(config)
        except (FileNotFoundError, NotADirectoryError):
            continue
        # tomllib recurses once per nesting level, so a small file of nested arrays
        # raises RecursionError; MemoryError covers what still fits under 2 MiB.
        except (OSError, ValueError, RecursionError, MemoryError) as error:
            if strict and isinstance(error, _ConfigTooLarge):
                raise CodexConfigUnchecked(
                    f"The Codex configuration {config} is over 2 MiB, too large for Raticode "
                    "to find its tool servers, so it can't turn them off for this turn. "
                    "Shorten or remove the file to use Codex here."
                ) from None
            complete = False
            if str(config) not in _codex_config_logged:
                _codex_config_logged.add(str(config))
                # Name the file and the kind of fault, never its contents.
                logger.info(
                    "Codex configuration %s can't be read (%s); selected MCP servers get "
                    "raticode_ names",
                    config,
                    type(error).__name__,
                )
            continue
        names.update(servers)
    return sorted(names), complete


class _ConfigTooLarge(ValueError):
    pass


def _codex_config_servers(config: Path) -> list[str]:
    status = config.stat()
    if stat.S_ISDIR(status.st_mode):
        raise IsADirectoryError(config)
    if not stat.S_ISREG(status.st_mode):
        # A FIFO or device could block the read or never end.
        raise ValueError("Codex configuration is not a regular file")
    if status.st_size > _CODEX_CONFIG_MAX_BYTES:
        raise _ConfigTooLarge("Codex configuration exceeds the supported size")
    with config.open("rb") as handle:
        # The file may grow after stat; never read past the limit.
        data = handle.read(_CODEX_CONFIG_MAX_BYTES + 1)
    if len(data) > _CODEX_CONFIG_MAX_BYTES:
        raise _ConfigTooLarge("Codex configuration exceeds the supported size")
    document = tomllib.loads(data.decode("utf-8"))  # Decode errors are ValueErrors.
    servers = document.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise ValueError("mcp_servers is not a table")
    return list(servers)
