"""The Linux terminal entry point."""

from __future__ import annotations

import argparse
import os
import signal
import sqlite3
import stat
import sys
import time
from contextlib import closing
from pathlib import Path

from . import __version__, agent, clients, profiles, report
from .contract import MAX_FRAME, Deadline, Fault, digest, dump, parse
from .delta import compare, native
from .server import Server, serve
from .state import Store, private_file
from .workspace import Workspace


def _add_provider(p):
    p.add_argument("-p", "--profile", help="operator profile from config.toml")
    p.add_argument("--agent", choices=sorted(clients.CLIENTS), help="use a headless CLI via stdin")
    p.add_argument("--executable", help="absolute program path instead of agent discovery")
    p.add_argument(
        "--local-provider",
        choices=["ollama", "lmstudio"],
        help="local Codex provider; requires --model",
    )
    p.add_argument("--backend", choices=["openai", "ollama", "cli"])
    p.add_argument("--model", help="model name understood by the client or local server")
    p.add_argument(
        "--url", help="loopback origin with port for HTTP or offline Copilot; no endpoint suffix"
    )
    p.add_argument("--argv", help="JSON argument vector starting with an absolute executable")
    p.add_argument(
        "--mode", choices=["text", "tools", "native", "framed"], help="text never grants Vox tools"
    )
    p.add_argument(
        "--pass-env", action="append", help="inherit this variable in a trusted CLI (repeatable)"
    )
    p.add_argument(
        "--key-env", help="environment variable holding a local server bearer credential"
    )


def _json(p):
    p.add_argument("--json", action="store_true", help="emit a single JSON value")


def _worker(p):
    p.add_argument("--worker", type=Path, help="absolute isolated comparison executable")
    p.add_argument("--sha256", help="independently reviewed worker digest; required with --worker")


def parser():
    p = argparse.ArgumentParser(
        prog="vox",
        description="Vox Pneuma · Linux terminal agent harness",
        epilog="First run: vox demo  |  Configure local models: vox init  |  Get help: vox run -h",
    )
    p.add_argument("--version", action="version", version="Vox Pneuma " + __version__)
    sub = p.add_subparsers(dest="action", required=True, title="commands")
    sub.add_parser("init", help="create an owner-only sample config; never overwrite")
    _json(sub.add_parser("agents", help="find supported CLI programs without launching them"))
    _json(sub.add_parser("demo", help="run the offline diagnostic loop (not a model)"))
    for name, help_text in [
        ("doctor", "validate configuration without launching the provider"),
        ("probe", "send a short prompt to the selected provider"),
        ("run", "ask once, from a prompt or stdin"),
        ("chat", "start an in-memory session"),
    ]:
        cmd = sub.add_parser(name, help=help_text, description=help_text)
        _add_provider(cmd)
        if name != "doctor":
            cmd.add_argument(
                "--timeout", type=int, default=120, help="whole request in seconds (1–3600)"
            )
        if name in ("run", "chat"):
            cmd.add_argument("--scope", help="allow reading exactly this active workspace receipt")
            cmd.add_argument(
                "--propose",
                action="store_true",
                help="allow one staged replacement; never writes the workspace",
            )
            cmd.add_argument("--steps", type=int, default=6, help="maximum model turns (1–32)")
        if name == "run":
            cmd.add_argument("prompt", nargs="?", help="omit or use - for standard input")
            cmd.add_argument("--id", help="idempotency key: 32 lowercase hex digits")
            group = cmd.add_mutually_exclusive_group()
            _json(group)
            group.add_argument(
                "--events", action="store_true", help="emit JSON Lines turn/tool events then answer"
            )
        elif name != "chat":
            _json(cmd)
    sub.add_parser(
        "mark", help="snapshot selected files and applicable AGENTS.md files"
    ).add_argument("files", nargs="+")
    check = sub.add_parser("check", help="detect file or guidance drift")
    check.add_argument("receipt")
    _worker(check)
    sub.add_parser(
        "retire", help="disable a receipt and discard associated proposals"
    ).add_argument("receipt")
    review = sub.add_parser("review", help="inspect a pending replacement and its approval code")
    review.add_argument("id")
    _json(review)
    apply = sub.add_parser("apply", help="apply one reviewed replacement to an unchanged file")
    apply.add_argument("id")
    apply.add_argument("--approve", required=True, help="digest printed by review")
    attest = sub.add_parser(
        "attest", help="record that a file matches the printable answer, not its correctness"
    )
    attest.add_argument("id")
    attest.add_argument("file", type=Path)
    attest.add_argument("--attempt", type=int, default=1, help="attempt number (1–100)")
    _json(sub.add_parser("history", help="show the last 50 runs, no transcripts"))
    status = sub.add_parser("status", help="show counts only")
    status.add_argument("--watch", action="store_true", help="repeat until Ctrl-C")
    _json(status)
    sub.add_parser("report", help="write a self-contained, counts-only HTML snapshot to stdout")
    _worker(sub.add_parser("delta", help="compare an ordered JSON input from stdin"))
    server = sub.add_parser("serve", help="run the optional local stdio comparison tool (MCP)")
    server.add_argument(
        "--allow-delta",
        action="store_true",
        help="explicitly grant this process the comparison tool",
    )
    server.add_argument(
        "--quota", type=int, default=4, help="attempts per rolling second, per process (1–100)"
    )
    _worker(server)
    return p


def _input(limit):
    data = sys.stdin.buffer.read(limit + 1)
    if len(data) > limit:
        raise Fault("limit")
    try:
        return data.decode("utf-8")
    except UnicodeError:
        raise Fault("invalid_request") from None


def _artifact(path):
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Fault("unsafe_file")
        raw = f.read(8 * MAX_FRAME + 1)
        if len(raw) > 8 * MAX_FRAME:
            raise Fault("limit")
        return digest(raw)


def _out(obj):
    print(dump(obj), flush=True)


def _reply(result, as_json=False):
    if as_json:
        _out(result)
    else:
        sys.stdout.write(agent.printable_answer(result["answer"]))
        sys.stdout.flush()
        if result["proposal"]:
            print("Pending change: vox review " + result["id"], file=sys.stderr)
        elif sys.stdout.isatty():
            print("Run " + result["id"], file=sys.stderr)


def _chat(db, ws, profile, opts):
    history = []
    interactive = sys.stdin.isatty()
    if interactive:
        print("Vox Pneuma  /  " + profile.backend + "  /  /help for controls", file=sys.stderr)
    while True:
        try:
            if interactive:
                print("vox › ", file=sys.stderr, end="", flush=True)
            line = sys.stdin.buffer.readline(65538)
            if not line:
                return 0
            if len(line) > 65537:
                raise Fault("limit")
            prompt = line.decode("utf-8").rstrip("\r\n")
            if not prompt.strip():
                continue
            if prompt in ("/quit", "/exit"):
                return 0
            if prompt == "/help":
                print("/clear  forget this dialogue\n/status  local run counts\n/quit  exit")
            elif prompt == "/clear":
                history.clear()
            elif prompt == "/status":
                print(report.summary(db.counts()))
            else:
                result = agent.run(db, ws, profile, prompt, history=history, **opts)
                _reply(result)
                history.extend(
                    [
                        {"role": "user", "content": prompt},
                        {"role": "assistant", "content": result["answer"]},
                    ]
                )
                history = history[-16:]
        except Fault as fault:
            if not interactive:
                raise
            _diagnostic(fault)


def _model(args, home):
    if args.action == "demo":
        profile = profiles.Provider("demo", "tools")
    else:
        profile = profiles.select(home, args)
    if args.action == "doctor":
        data = profile.describe()
        if args.json:
            _out(data)
        else:
            print(
                "\n".join(
                    k + ": " + agent.display(str(v)) for k, v in data.items() if v is not None
                )
            )
        return 0
    opts = {
        "scope": getattr(args, "scope", None),
        "propose": getattr(args, "propose", False),
        "timeout": getattr(args, "timeout", 120),
        "steps": getattr(args, "steps", 6),
    }
    with closing(Store(home)) as db:
        ws = Workspace(db)
        if args.action == "chat":
            return _chat(db, ws, profile, opts)
        if args.action == "run":
            if args.prompt in (None, "-") and sys.stdin.isatty():
                raise Fault("invalid_request", "Pass a prompt, pipe input or use vox chat.")
            prompt = _input(65536) if args.prompt in (None, "-") else args.prompt
        elif args.action == "probe":
            prompt = "Reply with the single word ready."
            opts["steps"] = 1
        else:
            prompt = "Exercise the local example."
        events = getattr(args, "events", False)
        result = agent.run(
            db,
            ws,
            profile,
            prompt,
            key=getattr(args, "id", None),
            emit=_out if events else None,
            **opts,
        )
        _reply(result, args.json or events)
    return 0


def _observer(args, home):
    if home.exists():
        from .state import private_home

        private_home(home)
    path = home / "ledger.db"
    if not path.exists():
        if path.is_symlink():
            raise Fault("unsafe_state")
        return [] if args.action == "history" else {}
    private_file(path)
    # URI read-only mode: observers cannot initialize, migrate or update state.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.row_factory = sqlite3.Row
        if args.action == "history":
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id,created,backend,attempt,status,steps,input_tokens,output_tokens FROM runs ORDER BY rowid DESC LIMIT 50"
                )
            ]
        return dict(db.execute("SELECT status,count(*) FROM runs GROUP BY status ORDER BY status"))


def _observe(args, home):
    while True:
        data = _observer(args, home)
        if args.action == "report":
            print(report.html(data))
        elif args.json:
            _out(data)
        elif args.action == "history":
            print(
                "UTC                  Run                               Backend  State       Turns"
            )
            for row in data:
                print(
                    agent.display(
                        "{created}  {id}  {backend:7}  {status:10}  {steps}".format(**row)
                    )
                )
        else:
            print(report.summary(data), flush=True)
        if not getattr(args, "watch", False):
            return 0
        time.sleep(1)


def _dispatch(args):
    action = args.action
    if action == "agents":
        rows = clients.discover()
        if args.json:
            _out(rows)
        else:
            for row in rows:
                path = agent.display(row["executable"] or "not found")
                print(f"{row['name']:8} {row['client']:20} {path}")
            print(
                "Discovery only. No client was started. Use vox doctor --agent NAME for configuration."
            )
        return 0
    if action == "attest" and not 1 <= args.attempt <= 100:
        raise Fault("invalid_request", "--attempt must be between 1 and 100.")
    home = Path(os.environ.get("VOX_HOME", str(Path.home() / ".local/state/vox-pneuma")))
    if not home.is_absolute():
        raise Fault("unsafe_state")
    if action == "init":
        print(agent.display(str(profiles.init(home))))
        return 0
    if action in ("demo", "run", "probe", "chat", "doctor"):
        return _model(args, home)
    if action in ("status", "history", "report"):
        return _observe(args, home)
    if action == "serve" and (not 1 <= args.quota <= 100 or (args.worker and not args.allow_delta)):
        raise Fault("denied")
    peer = None
    timer = Deadline.after(5000)
    if action in ("serve", "delta", "check"):
        if (args.worker is None) != (args.sha256 is None):
            raise Fault("invalid_request", "--worker and --sha256 are a required pair.")
        if args.worker:
            peer = native(args.worker, args.sha256, timer)
    if action == "serve":
        return serve(Server(args.allow_delta, peer, quota=args.quota))
    if action == "delta":
        _out(compare(parse(_input(MAX_FRAME)), peer, timer))
        return 0
    with closing(Store(home)) as db:
        ws = Workspace(db)
        if action == "mark":
            print(ws.mark(args.files))
        elif action == "retire":
            ws.retire(args.receipt)
            print("retired")
        elif action == "check":
            result = ws.check(args.receipt, peer, timer)
            _out(result)
            return {"unknown": 2, "drift": 3, "unchanged": 0}[result["status"]]
        elif action == "attest":
            fresh = db.attest(args.id, args.attempt, _artifact(args.file))
            print("attested: answer bytes match" if fresh else "already attested")
        elif action == "review":
            review = ws.review(args.id)
            if args.json:
                _out(review)
            else:
                print(review["diff"], end="")
                print("Approval: " + review["approval"])
        elif action == "apply":
            ws.apply(args.id, args.approve)
            print("applied; inspect the diff and run your tests")
        else:
            raise Fault("invalid_request")
    return 0


def _diagnostic(fault):
    print("vox: " + fault.code + (" — " + fault.hint if fault.hint else ""), file=sys.stderr)


def _cancel(signum, frame):
    raise KeyboardInterrupt


def main():
    if sys.platform != "linux":
        print("vox: Linux is required", file=sys.stderr)
        return 2
    os.umask(0o077)
    signal.signal(signal.SIGTERM, _cancel)
    signal.signal(signal.SIGHUP, _cancel)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        return _dispatch(parser().parse_args())
    except KeyboardInterrupt:
        print("vox: cancelled", file=sys.stderr)
        return 130
    except BrokenPipeError:
        # Prevent a second failed flush at interpreter shutdown.
        fd = os.open(os.devnull, os.O_WRONLY)
        os.dup2(fd, sys.stdout.fileno())
        os.close(fd)
        return 2
    except Fault as fault:
        _diagnostic(fault)
    except (OSError, sqlite3.Error, UnicodeError):
        print("vox: I/O failure — check file access, encoding and private state", file=sys.stderr)
    return 2
