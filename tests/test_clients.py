"""Named CLI contracts. Executables here are recorders, not vendor binaries."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLIENTS = {
    "claude": ("ANTHROPIC_API_KEY", "CLAUDE_CONFIG_DIR"),
    "codex": ("CODEX_API_KEY", "CODEX_HOME"),
    "copilot": ("COPILOT_GITHUB_TOKEN", "COPILOT_HOME"),
    "grok": ("XAI_API_KEY", "GROK_HOME"),
}

RECORDER = r"""#!/usr/bin/python3 -I
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
data = sys.stdin.read()
path = Path(__file__).parent
name = Path(__file__).name
log = path / "calls"
with log.open("a") as f:
    print(json.dumps({"args": args, "data": data, "name": name,
                      "home": os.environ["HOME"], "cwd": os.getcwd(),
                      "vars": sorted(os.environ), "model": os.getenv("COPILOT_MODEL"),
                      "offline": os.getenv("COPILOT_OFFLINE"),
                      "origin": os.getenv("COPILOT_PROVIDER_BASE_URL"),
                      "wire": os.getenv("COPILOT_PROVIDER_WIRE_API"),
                      "cli_guard": [os.getenv("COPILOT_DISABLE_LOGIN_SHELL_ENV"),
                                    os.getenv("GROK_DISABLE_AUTOUPDATER")]}), file=f)
if data == "fail":
    print("untrusted diagnostic", file=sys.stderr)
    print("not a reply")
    sys.exit(7)
if data.startswith("{"):
    packet = json.loads(data)
    last = packet["messages"][-1]
    if last["role"] == "tool":
        print(json.dumps({"answer": json.loads(last["content"])["text"]}))
    else:
        print(json.dumps({"tool":"read_file","arguments":{"path":"item.txt"}}))
else:
    print("reply from " + name)
"""


class ClientCommands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "client bin"
        self.work = self.root / "work"
        self.state = self.root / "state"
        self.bin.mkdir()
        self.work.mkdir()
        for name in CLIENTS:
            dest = self.bin / name
            dest.write_text(RECORDER)
            dest.chmod(0o700)
        self.env = {
            "PATH": str(self.bin),
            "HOME": str(self.root),
            "TMPDIR": str(self.root),
            "VOX_HOME": str(self.state),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
            "LANG": "C.UTF-8",
            "NO_INHERIT": "canary",
        }
        for auth, home in CLIENTS.values():
            self.env[auth] = "test-only-value"
            self.env[home] = str(self.root)

    def vox(self, *args, stdin="", rc=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "vox", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=self.env,
            cwd=self.work,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, rc, (proc.stdout[:300], proc.stderr[:300]))
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("test-only-value", proc.stdout + proc.stderr)
        return proc

    def calls(self):
        path = self.bin / "calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_discovery_and_doctor_never_launch_or_open_state(self):
        rows = json.loads(self.vox("agents", "--json").stdout)
        self.assertEqual([row["name"] for row in rows], sorted(CLIENTS))
        self.assertIn("GitHub Copilot CLI", self.vox("agents").stdout)
        for row in rows:
            name = row["name"]
            self.assertEqual(row["executable"], str(self.bin / name))
            self.assertEqual(row["credential_env"], CLIENTS[name][0])
            self.assertEqual(row["home_env"], CLIENTS[name][1])
            spec = json.loads(self.vox("doctor", "--agent", name, "--json").stdout)
            self.assertEqual(spec["backend"], name)
            self.assertEqual(spec["probe"], "configuration only")
            self.assertEqual(spec["mode"], "text")
        self.assertFalse(self.state.exists())
        self.assertFalse(self.calls())

    def test_cwd_and_relative_path_entries_are_not_discovered(self):
        suspect = self.work / "copilot"
        suspect.write_text(RECORDER)
        suspect.chmod(0o700)
        alias = self.root / "alias"
        alias.symlink_to(self.work, target_is_directory=True)
        self.env["PATH"] = f".:{self.work}::{alias}:../client bin"
        self.assertTrue(
            all(not row["executable"] for row in json.loads(self.vox("agents", "--json").stdout))
        )
        issue = self.vox("run", "--agent", "copilot", "test", rc=2)
        self.assertIn("unavailable", issue.stderr)
        self.assertFalse((self.work / "calls").exists())
        self.assertFalse(self.state.exists())
        self.vox("run", "--agent", "copilot", "--executable", str(self.bin / "copilot"), "test")
        self.assertEqual(len(self.calls()), 1)

    def test_stdin_flags_and_no_ambient_authentication(self):
        prompt = "--flag\n$HOME ; $(printf ignore) 🦉\n"
        for name in CLIENTS:
            with self.subTest(client=name):
                r = self.vox("run", "--agent", name, "--model", "local:1/b", stdin=prompt)
                self.assertEqual(r.stdout, f"reply from {name}\n")
                rec = self.calls()[-1]
                self.assertEqual(rec["data"], prompt)
                self.assertEqual(rec["name"], name)
                self.assertEqual(rec["home"], rec["cwd"])
                self.assertFalse(Path(rec["home"]).exists())
                self.assertNotIn("NO_INHERIT", rec["vars"])
                for key, home in CLIENTS.values():
                    self.assertNotIn(key, rec["vars"])
                    self.assertNotIn(home, rec["vars"])
                args = rec["args"]
                self.assertNotIn(prompt, args)
                self.assertNotIn("--always-approve", args)
                self.assertNotIn("--allow-all", args)
                self.assertEqual(args[args.index("--model") + 1], "local:1/b")
                if name == "claude":
                    self.assertIn("--bare", args)
                    self.assertIn("--print", args)
                    self.assertEqual(args[args.index("--tools") + 1], "")
                    self.assertIn("--no-session-persistence", args)
                elif name == "codex":
                    self.assertEqual((args[0], args[-1]), ("exec", "-"))
                    self.assertIn("--ephemeral", args)
                    self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
                    self.assertNotIn("--oss", args)
                elif name == "copilot":
                    self.assertIn("--silent", args)
                    self.assertNotIn("-p", args)
                    self.assertIn("--disable-builtin-mcps", args)
                    self.assertIn("--no-ask-user", args)
                    # A bare '*' rule is rejected; a valueless --available-tools
                    # restores the client's default tools instead of clearing them.
                    self.assertEqual(args[args.index("--available-tools") + 1], "")
                    deny = args.index("--deny-tool") + 1
                    self.assertEqual(
                        args[deny : deny + 5], ["shell", "write", "read", "url", "memory"]
                    )
                    self.assertNotIn("*", args)
                    self.assertNotIn("--allow-all-tools", args)
                    self.assertEqual(args[args.index("--stream") + 1], "off")
                    self.assertEqual(rec["cli_guard"][0], "1")
                else:
                    self.assertEqual(args[-1], "-p")
                    self.assertIn("--no-memory", args)
                    self.assertIn("--no-subagents", args)
                    self.assertIn("--disable-web-search", args)
                    self.assertEqual(args[args.index("--permission-mode") + 1], "dontAsk")
                    self.assertEqual(args[args.index("--deny") + 1], "*")
                    self.assertEqual(args[args.index("--tools") + 1], "WebSearch")
                    self.assertEqual(args[args.index("--disallowed-tools") + 1], "WebSearch")
                    self.assertEqual(rec["cli_guard"][1], "1")
        records = json.loads(self.vox("history", "--json").stdout)
        self.assertCountEqual((row["backend"] for row in records), CLIENTS)
        self.assertNotIn(b"test-only-value", (self.state / "ledger.db").read_bytes())

    def test_environment_grants_are_explicit_and_client_specific(self):
        for name, (auth, home) in CLIENTS.items():
            with self.subTest(client=name):
                self.vox("probe", "--agent", name, "--pass-env", auth)
                rec = self.calls()[-1]
                self.assertIn(auth, rec["vars"])
                self.assertNotIn(home, rec["vars"])
                self.assertNotIn("test-only-value", str(rec["args"]))
                self.assertIn("ready", rec["data"])
                self.vox("probe", "--agent", name, "--pass-env", home)
                login = self.calls()[-1]
                self.assertIn(home, login["vars"])
                self.assertNotIn(auth, login["vars"])
                if name == "claude":
                    self.assertNotIn("--bare", login["args"])
                    self.assertIn("--safe-mode", login["args"])
        self.assertNotIn(b"test-only-value", (self.state / "ledger.db").read_bytes())

    def test_invalid_selection_fails_before_dispatch(self):
        self.env["XAI_API_KEY"] = ""
        self.env["COPILOT_HOME"] = "relative"
        bad = [
            ["--agent", "grok", "--backend", "cli", "--argv", '["/bin/cat"]'],
            ["--agent", "copilot", "--executable", "copilot"],
            ["--agent", "copilot", "--pass-env", "COPILOT_HOME"],
            ["--agent", "claude", "--pass-env", "COPILOT_GITHUB_TOKEN"],
            ["--agent", "claude", "--pass-env", "HOME"],
            ["--agent", "grok", "--pass-env", "XAI_API_KEY"],
            ["--agent", "grok", "--url", "http://127.0.0.1:8080"],
            ["--agent", "claude", "--key-env", "ANTHROPIC_API_KEY"],
            ["--agent", "codex", "--local-provider", "ollama"],
            [
                "--agent",
                "codex",
                "--local-provider",
                "ollama",
                "--model",
                "x",
                "--pass-env",
                "CODEX_API_KEY",
            ],
            ["--agent", "copilot", "--local-provider", "ollama", "--model", "x"],
            ["--agent", "copilot", "-p", "foo"],
            ["--agent", "copilot", "--mode", "native"],
            ["--agent", "codex", "--mode", "framed"],
            *(["--agent", "claude", "--model", v] for v in ("", "{prompt}", "a\nb", " ")),
            ["--agent", "codex", "--model=--help"],
        ]
        for flags in bad:
            with self.subTest(flags=flags):
                self.assertIn("invalid_config", self.vox("run", *flags, "hello", rc=2).stderr)
        self.assertFalse(self.calls())
        self.assertFalse(self.state.exists())

    def test_copilot_loopback_sets_offline_mode_without_inheriting_an_account(self):
        self.env.update(
            GH_TOKEN="test-only-value",
            GITHUB_TOKEN="test-only-value",
            COPILOT_PROVIDER_API_KEY="test-only-value",
            COPILOT_PROVIDER_BASE_URL="https://ignored.example",
            COPILOT_OFFLINE="false",
            COPILOT_MODEL="unrelated",
        )
        self.vox("init")
        self.vox("run", "-p", "copilot_local", "from profile")
        for origin, model, expected in [
            ("http://127.0.0.1:11434", "small:latest", "127.0.0.1"),
            ("http://[::1]:5000/", "local", "::1"),
        ]:
            flags = ["--agent", "copilot", "--model", model, "--url", origin]
            config = json.loads(self.vox("doctor", *flags, "--json").stdout)
            self.assertEqual(config["host"], expected)
            self.vox("run", *flags, "from arguments")
        observed = self.calls()
        self.assertEqual(len(observed), 3)
        for rec, base, model in zip(
            observed,
            ("http://127.0.0.1:8080", "http://127.0.0.1:11434", "http://[::1]:5000"),
            ("local", "small:latest", "local"),
            strict=True,
        ):
            self.assertEqual(rec["name"], "copilot")
            self.assertEqual(rec["origin"], base + "/v1")
            self.assertEqual(rec["model"], model)
            self.assertEqual(rec["offline"], "true")
            self.assertEqual(rec["wire"], "completions")
            for var in (
                "GH_TOKEN",
                "GITHUB_TOKEN",
                "COPILOT_GITHUB_TOKEN",
                "COPILOT_HOME",
                "COPILOT_PROVIDER_API_KEY",
            ):
                self.assertNotIn(var, rec["vars"])

    def test_copilot_loopback_rejects_missing_model_nonlocal_origins_and_grants(self):
        flags = ["--agent", "copilot", "--url", "http://127.0.0.1:8080"]
        invalid = [flags]
        for var in (
            "COPILOT_HOME",
            "COPILOT_GITHUB_TOKEN",
            "COPILOT_OFFLINE",
            "COPILOT_PROVIDER_BASE_URL",
        ):
            invalid.append([*flags, "--model", "small", "--pass-env", var])
        for url in (
            "http://localhost:80",
            "https://example.org:443",
            "http://127.0.0.1:1/v1",
            "http://[::1]:0",
            "http://127.0.0.1:65536",
            "http://user@127.0.0.1:80",
            "",
        ):
            invalid.append([*flags[:-1], url, "--model", "small"])
        for params in invalid:
            with self.subTest(flags=params):
                self.assertIn("invalid_config", self.vox("run", *params, "hello", rc=2).stderr)
        self.assertFalse(self.calls())
        self.assertFalse(self.state.exists())

    def test_backend_errors_have_no_partial_reply_or_stderr_leak(self):
        key = "b" * 32
        flags = ["run", "--agent", "copilot", "--id", key, "fail"]
        result = self.vox(*flags, rc=2)
        self.assertEqual(result.stdout, "")
        self.assertIn("operation_failed", result.stderr)
        self.assertNotIn("untrusted diagnostic", result.stderr)
        self.assertIn("duplicate", self.vox(*flags, rc=2).stderr)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(json.loads(self.vox("history", "--json").stdout)[0]["status"], "failed")

    def test_profile_and_codex_local_routing(self):
        self.vox("init")
        config = self.state / "config.toml"
        config.write_text(
            'default="oss"\n[profiles.oss]\nagent="codex"\nlocal_provider="ollama"\nmodel="small"\n'
        )
        self.vox("run", "hello")
        rec = self.calls()[-1]
        self.assertIn("--oss", rec["args"])
        self.assertEqual(rec["args"][rec["args"].index("--local-provider") + 1], "ollama")
        self.assertEqual(rec["args"][rec["args"].index("--model") + 1], "small")
        self.vox("run", "--agent", "copilot", "hello")
        self.assertEqual(self.calls()[-1]["name"], "copilot")
        for item in (
            "agent=[]",
            'agent="unknown"',
            'agent="claude"\nmodel=0',
            'agent="copilot"\npass_env=[1]',
        ):
            config.write_text("[profiles.bad]\n" + item + "\n")
            self.assertIn("invalid_config", self.vox("doctor", "-p", "bad", rc=2).stderr)
        self.assertEqual(len(self.calls()), 2)

    def test_chat_replays_only_recent_dialogue_and_clear_resets(self):
        self.vox("chat", "--agent", "copilot", stdin="first\nsecond\n/clear\nthird\n/quit\n")
        one, two, three = self.calls()
        self.assertEqual(one["data"], "first")
        self.assertIn("user: first\nassistant: reply from copilot", two["data"])
        self.assertIn("user: second", two["data"])
        self.assertEqual(three["data"], "third")

    def test_scope_tools_use_stdin_not_arguments(self):
        (self.work / "item.txt").write_text("untrusted-file-content\n")
        scope = self.vox("mark", "item.txt").stdout.strip()
        for name in CLIENTS:
            with self.subTest(client=name):
                result = self.vox(
                    "run", "--agent", name, "--mode", "tools", "--scope", scope, "--json", "inspect"
                )
                reply = json.loads(result.stdout)
                self.assertEqual(reply["steps"], 2)
                self.assertEqual(reply["answer"], "untrusted-file-content\n")
                last = self.calls()[-1]
                self.assertNotIn("untrusted-file-content", str(last["args"]))
                self.assertIn("untrusted-file-content", last["data"])
        self.assertNotIn(b"untrusted-file-content", (self.state / "ledger.db").read_bytes())
