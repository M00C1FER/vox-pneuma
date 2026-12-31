"""Headless CLI adapters. Discovery checks files, never credentials or processes."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .contract import Fault


@dataclass(frozen=True)
class Client:
    title: str
    credential: str
    home: str
    options: tuple[str, ...]
    flags: tuple[str, ...]
    defaults: tuple[tuple[str, str], ...] = ()


CLIENTS = {
    "claude": Client(
        "Claude Code",
        "ANTHROPIC_API_KEY",
        "CLAUDE_CONFIG_DIR",
        ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_BASE_URL"),
        (
            "--print",
            "--no-session-persistence",
            "--tools",
            "",
            "--strict-mcp-config",
            "--disable-slash-commands",
        ),
        (("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1"),),
    ),
    "codex": Client(
        "Codex CLI",
        "CODEX_API_KEY",
        "CODEX_HOME",
        ("OLLAMA_NO_CLOUD",),
        (
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--sandbox",
            "read-only",
            "--no-subagents",
            "--no-read-memories",
            "--disable",
            "shell_tool",
            "--disable",
            "hooks",
            "--color",
            "never",
        ),
    ),
    "copilot": Client(
        "GitHub Copilot CLI",
        "COPILOT_GITHUB_TOKEN",
        "COPILOT_HOME",
        (
            "GH_TOKEN",
            "GITHUB_TOKEN",
            "COPILOT_OFFLINE",
            "COPILOT_PROVIDER_BASE_URL",
            "COPILOT_MODEL",
            "COPILOT_PROVIDER_WIRE_API",
            "COPILOT_PROVIDER_MAX_PROMPT_TOKENS",
            "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS",
            "COPILOT_PROVIDER_TYPE",
            "COPILOT_PROVIDER_API_KEY",
        ),
        (
            "--silent",
            "--no-color",
            "--no-ask-user",
            "--no-auto-update",
            "--disable-builtin-mcps",
            "--disable-client-telemetry",
            "--no-custom-instructions",
            "--available-tools",
            "",
            "--deny-tool",
            "shell",
            "write",
            "read",
            "url",
            "memory",
            "--stream",
            "off",
            "--sync-session=off",
        ),
        (("COPILOT_DISABLE_LOGIN_SHELL_ENV", "1"),),
    ),
    "grok": Client(
        "Grok Build",
        "XAI_API_KEY",
        "GROK_HOME",
        ("GROK_MODELS_BASE_URL", "GROK_MODELS_LIST_URL", "GROK_XAI_API_BASE_URL"),
        (
            "--permission-mode",
            "dontAsk",
            "--deny",
            "*",
            "--no-memory",
            "--no-subagents",
            "--no-plan",
            "--disable-web-search",
            # An empty --tools leaves Grok's defaults enabled. List only
            # the disabled search tool, then explicitly exclude it too.
            "--tools",
            "WebSearch",
            "--disallowed-tools",
            "WebSearch",
            "--output-format",
            "plain",
            "--max-turns",
            "1",
            "--verbatim",
        ),
        (("GROK_DISABLE_AUTOUPDATER", "1"),),
    ),
}


def environment(profile):
    """Return only explicitly granted values and fixed preset settings."""
    extra = {name: os.environ[name] for name in profile.pass_env}
    client = CLIENTS.get(profile.backend)
    if client:
        extra.update(client.defaults)
    if profile.backend == "copilot" and profile.host:
        host = "[::1]" if profile.host == "::1" else profile.host
        extra.update(
            COPILOT_OFFLINE="true",
            COPILOT_PROVIDER_BASE_URL=f"http://{host}:{profile.port}/v1",
            COPILOT_PROVIDER_WIRE_API="completions",
            COPILOT_MODEL=profile.model,
        )
    return extra


def _runnable(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _find(name):
    # Never take the current project as a PATH directory, even through an alias.
    for directory in os.get_exec_path():
        if not os.path.isabs(directory) or not directory.isprintable():
            continue
        try:
            if os.path.samefile(directory, "."):
                continue
        except OSError:
            continue
        candidate = os.path.join(directory, name)
        if _runnable(candidate):
            return candidate
    return None


def discover():
    return [
        {
            "name": name,
            "client": spec.title,
            "executable": _find(name),
            "credential_env": spec.credential,
            "home_env": spec.home,
        }
        for name, spec in sorted(CLIENTS.items())
    ]


def _grants(spec, allow, local):
    permitted = ("OLLAMA_NO_CLOUD",) if local else (spec.credential, spec.home, *spec.options)
    if (
        not isinstance(allow, list)
        or any(name not in permitted for name in allow)
        or len(allow) != len(set(allow))
    ):
        raise Fault("invalid_config", "Select each supported client variable at most once.")
    for name in allow:
        value = os.environ.get(name)
        if value is None:
            raise Fault("unavailable", "A selected client variable is unset.")
        if not value.strip() or not value.isprintable():
            raise Fault("invalid_config", "A selected client variable is empty or invalid.")
        if name == spec.home and not (os.path.isabs(value) and os.path.isdir(value)):
            raise Fault("invalid_config", "The client home must be an existing absolute directory.")
    return tuple(allow)


def configure(item):
    name = item["agent"]
    model = item.get("model", "")
    local = item.get("local_provider")
    if (
        not isinstance(name, str)
        or name not in CLIENTS
        or set(item) - {"agent", "mode", "model", "executable", "pass_env", "local_provider"}
        or item.get("mode", "text") not in ("text", "tools")
    ):
        raise Fault("invalid_config", "Choose one agent, with text or tools mode.")
    if "model" in item and (
        not isinstance(model, str)
        or not 1 <= len(model) <= 256
        or not model.isprintable()
        or any(c.isspace() for c in model)
        or model.startswith("-")
        or "{prompt}" in model
    ):
        raise Fault("invalid_config", "Specify a model name, not a command or prompt.")
    if "local_provider" in item and (
        name != "codex" or local not in ("ollama", "lmstudio") or not model
    ):
        raise Fault("invalid_config", "A local provider requires Codex and an explicit model.")
    spec = CLIENTS[name]
    grants = _grants(spec, item.get("pass_env", []), local)
    if "executable" in item:
        program = item["executable"]
        if not isinstance(program, str) or not program.isprintable() or not os.path.isabs(program):
            raise Fault("invalid_config", "Use an absolute executable path.")
    else:
        program = _find(name)
    if not program or not _runnable(program):
        raise Fault(
            "unavailable", "Install the selected CLI or set --executable to its absolute path."
        )
    args = [program, *spec.flags]
    if name == "claude":
        login = spec.home in grants or "CLAUDE_CODE_OAUTH_TOKEN" in grants
        args.append("--safe-mode" if login else "--bare")
    if local:
        args.extend(("--oss", "--local-provider", local))
    if model:
        args.extend(("--model", model))
    # These clients read the prompt from stdin with different argument conventions.
    if name == "codex":
        args.append("-")
    elif name == "grok":
        args.append("-p")
    return tuple(args), grants
