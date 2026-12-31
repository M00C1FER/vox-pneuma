"""Operator-selected provider profiles. Never search the working tree for config."""

from __future__ import annotations

import os
import re
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import clients
from .contract import Fault, parse
from .state import private_file, private_home

EXAMPLE = """# Specify a profile with -p. Edit the model names to match your installation.
default = "local"

[profiles.local]
backend = "openai"
url = "http://127.0.0.1:8080"
model = "local"

[profiles.ollama]
backend = "ollama"
model = "qwen2.5:0.5b"
url = "http://127.0.0.1:11434"

# Loopback test of CLI plumbing only. Not a language model.
[profiles.pipe]
backend = "cli"
argv = ["/bin/cat"]

# Optional CLI profiles. These do not log in or inherit your account automatically.
[profiles.claude]
agent = "claude"
pass_env = ["ANTHROPIC_API_KEY"]

[profiles.codex]
agent = "codex"
pass_env = ["CODEX_API_KEY"]

[profiles.copilot]
agent = "copilot"
pass_env = ["COPILOT_GITHUB_TOKEN"]

# Separate local mode: no account, no client home, no provider credentials.
[profiles.copilot_local]
agent = "copilot"
url = "http://127.0.0.1:8080"
model = "local"

[profiles.grok]
agent = "grok"
pass_env = ["XAI_API_KEY"]
"""


def init(home):
    path = private_home(home) / "config.toml"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise Fault("conflict", "config.toml already exists; edit it instead.") from None
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(EXAMPLE)
    return path


def _valid_name(value):
    return isinstance(value, str) and bool(value.strip())


def _profile(home, name):
    if name is not None and not _valid_name(name):
        raise Fault("invalid_config", "Choose a nonempty profile name.")
    path = home / "config.toml"
    if not path.exists() and not path.is_symlink():
        raise Fault("not_configured", "Run vox init or specify --backend and its arguments.")
    private_home(home)
    private_file(path)
    if path.stat().st_size > 65536:
        raise Fault("invalid_config")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        if set(data) - {"default", "profiles"}:
            raise Fault("invalid_config")
        profiles = data["profiles"]
        if not isinstance(profiles, dict) or (
            "default" in data and not _valid_name(data["default"])
        ):
            raise Fault("invalid_config")
        item = profiles[data["default"] if name is None else name]
        if not isinstance(item, dict):
            raise Fault("invalid_config")
    except (KeyError, TypeError, ValueError):
        raise Fault("invalid_config", "Check the selected profile and config.toml.") from None
    return item


def _env_name(value):
    if not isinstance(value, str) or not re.fullmatch("[A-Za-z_][A-Za-z0-9_]{0,127}", value):
        raise Fault("invalid_config")
    if value not in os.environ:
        raise Fault("unavailable", "A selected environment variable is unset.")
    return value


def _loopback(url):
    try:
        if not isinstance(url, str) or not re.fullmatch(
            r"http://(?:127\.0\.0\.1|\[::1\]):[0-9]{1,5}/?", url
        ):
            raise ValueError
        parts = urlsplit(url)
        if not parts.port:
            raise ValueError
    except ValueError:
        raise Fault(
            "invalid_config", "Use a literal loopback origin, e.g. http://127.0.0.1:8080."
        ) from None
    return parts.hostname, parts.port


@dataclass(frozen=True)
class Provider:
    backend: str
    mode: str = "text"
    model: str = ""
    host: str = ""
    port: int = 0
    argv: tuple[str, ...] = ()
    pass_env: tuple[str, ...] = ()
    key_env: str = ""

    def describe(self):
        return {
            "backend": self.backend,
            "mode": self.mode,
            "model": self.model or None,
            "executable": self.argv[0] if self.argv else None,
            "host": self.host or None,
            "port": self.port or None,
            "probe": "configuration only",
        }


def select(home: Path, args) -> Provider:
    direct = {
        k: getattr(args, k, None)
        for k in (
            "agent",
            "executable",
            "local_provider",
            "backend",
            "model",
            "url",
            "argv",
            "pass_env",
            "key_env",
            "mode",
        )
    }
    direct = {k: v for k, v in direct.items() if v is not None}
    if "argv" in direct:
        direct["argv"] = parse(direct["argv"], "invalid_config", 65536)
    if args.profile is not None or not ({"agent", "backend"} & direct.keys()):
        if set(direct) - {"mode", "model"}:
            raise Fault("invalid_config", "Do not mix profile and transport flags.")
        item = {**_profile(home, args.profile), **direct}
    else:
        item = direct
    backend = item.get("backend")
    mode = item.get("mode", "text")
    if "agent" in item:
        host, port = "", 0
        if "url" in item:
            if (
                item["agent"] != "copilot"
                or not item.get("model")
                or item.get("pass_env", []) != []
            ):
                raise Fault(
                    "invalid_config",
                    "A CLI URL requires Copilot, --model and no environment grants.",
                )
            host, port = _loopback(item.pop("url"))
        args_vector, grants = clients.configure(item)
        return Provider(
            item["agent"],
            mode,
            item.get("model", ""),
            host,
            port,
            argv=args_vector,
            pass_env=grants,
        )
    if backend == "cli":
        argv = item.get("argv")
        allow = item.get("pass_env", [])
        if (
            set(item) - {"backend", "mode", "argv", "pass_env"}
            or mode not in ("text", "tools", "framed")
            or not isinstance(argv, list)
            or not 1 <= len(argv) <= 128
            or not isinstance(allow, list)
            or not all(isinstance(s, str) and "\0" not in s and len(s) <= 65536 for s in argv)
            or argv.count("{prompt}") > 1
            or not os.path.isabs(argv[0])
        ):
            raise Fault(
                "invalid_config",
                "Use an absolute executable and a JSON argv array. No shell is inserted.",
            )
        if mode != "text" and "{prompt}" in argv:
            raise Fault("invalid_config", "CLI tools and framed modes require stdin, not {prompt}.")
        if not os.access(argv[0], os.X_OK) or not stat.S_ISREG(os.stat(argv[0]).st_mode):
            raise Fault("unavailable", "CLI executable is missing or is not executable.")
        return Provider(backend, mode, argv=tuple(argv), pass_env=tuple(map(_env_name, allow)))
    if (
        backend not in ("openai", "ollama")
        or mode not in ("text", "native", "tools")
        or set(item) - {"backend", "mode", "url", "model", "key_env"}
    ):
        raise Fault("invalid_config")
    model = item.get("model")
    if (
        not isinstance(model, str)
        or not model.isprintable()
        or not model.strip()
        or len(model) > 256
    ):
        raise Fault("invalid_config", "Choose a model with --model or set it in the profile.")
    port = 11434 if backend == "ollama" else 8080
    url = item.get("url", f"http://127.0.0.1:{port}")
    host, port = _loopback(url)
    key = _env_name(item["key_env"]) if "key_env" in item else ""
    if key:
        value = os.environ.get(key)
        if not value or not value.isascii() or not value.isprintable():
            raise Fault("invalid_config")
    return Provider(backend, mode, model, host, port, key_env=key)
