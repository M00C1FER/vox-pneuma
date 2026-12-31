"""Black-box and contract gates. Numbered cases use the public Linux core."""

import fcntl
import hashlib
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from vox.contract import Binding, Deadline, Fault, Grant, Request, call, dump, parse
from vox.delta import DELTA, FEATURES, compare, native, reference
from vox.process import run_child
from vox.server import Server
from vox.state import Store
from vox.workspace import Workspace

SAMPLE = {
    "before": [["1", "a"], ["2", "b"], ["3", "c"]],
    "after": [["3", "d"], ["4", "e"], ["1", "a"]],
}
EXPECTED = {"added": ["4"], "changed": ["3"], "removed": ["2"]}
ALLOW = Grant(frozenset({DELTA}))


def answer(frame, result=None, **changes):
    typed = {name: frame[name] for name in ("id", "attempt", "method")}
    typed["result"] = EXPECTED if result is None else result
    typed.update(changes)
    return dump(typed)


def double(fn):
    return Binding(DELTA, FEATURES, lambda frame, timer: fn(frame))


@contextmanager
def vox_process(home, *args, stderr=None):
    proc = subprocess.Popen(
        [sys.executable, "-m", "vox", *args],
        cwd=Path(__file__).resolve().parent.parent,
        env=dict(os.environ, VOX_HOME=str(home)),
        stdout=subprocess.PIPE,
        stderr=stderr,
    )
    with proc.stdout, proc.stderr or nullcontext():
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
                    raise


def watch_line(stream):
    end = time.monotonic() + 5
    fd = stream.fileno()
    os.set_blocking(fd, False)
    line = bytearray()
    while len(line) < 4096:
        left = end - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            raise AssertionError("status watcher timed out before a complete line")
        try:
            chunk = os.read(fd, 4096 - len(line))
        except BlockingIOError:
            continue
        if not chunk:
            raise AssertionError("status watcher closed before a complete line")
        line.extend(chunk)
        if b"\n" in chunk:
            return bytes(line).partition(b"\n")[0]
    raise AssertionError("status line too long")


class Acceptance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "work"
        self.root.mkdir()
        (self.root / "a.txt").write_text("a\n")
        self.db = Store(self.base / "state")
        self.addCleanup(self.db.close)
        self.ws = Workspace(self.db, self.root)
        self.request = Request(DELTA)
        self.timer = Deadline.after(10_000)
        self.key = uuid.uuid4().hex

    def fault(self, code, fn, *args, **kwargs):
        with self.assertRaises(Fault) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def dispatch(self, peer, grant=ALLOW, **kwargs):
        return call(self.request, SAMPLE, self.timer, grant, peer, **kwargs)

    def test_A01_no_discovery_by_runtime_name(self):
        with patch("shutil.which", return_value="/bin/go"), patch("subprocess.Popen") as start:
            self.fault("unavailable", self.dispatch, None)
            self.fault("unavailable", native, self.base / "absent", "0" * 64, self.timer)
            start.assert_not_called()

    def test_A02_require_method_and_feature(self):
        send = Mock()
        for peer in (Binding("scope.delta/v2", FEATURES, send), Binding(DELTA, frozenset(), send)):
            self.fault("incompatible", self.dispatch, peer)
        send.assert_not_called()

    def test_A03_identity_cannot_grant_authority(self):
        send = Mock()
        self.fault(
            "denied",
            call,
            self.request,
            {"owner": "operator", "priority": "critical"},
            self.timer,
            Grant(frozenset()),
            Binding(DELTA, FEATURES, send),
        )
        send.assert_not_called()

    def test_A04_channel_is_local_only(self):
        send = Mock()
        for origin in ("remote", "delegated"):
            self.fault(
                "denied",
                self.dispatch,
                Binding(DELTA, FEATURES, send),
                Grant(ALLOW.methods, origin),
            )
        send.assert_not_called()

    def test_A05_lifetime_is_consumed(self):
        clock = Mock(return_value=1_000_000_000)
        self.timer = Deadline.from_stamp(30, 1000, now_ms=5000, clock=clock)
        self.assertEqual(self.timer.left(), 26_000)
        clock.return_value += 5_000_000
        seen = []
        self.dispatch(double(lambda f: seen.append(f["remaining_ms"]) or answer(f)))
        self.assertEqual(seen, [25_995])

    def test_A06_exclusive_expiry_including_late_reply(self):
        self.fault("expired", Deadline.from_stamp, 30, 1000, now_ms=31000)
        clock = Mock(return_value=0)
        self.timer = Deadline.after(1, clock=clock)

        def late(frame):
            clock.return_value = 1_000_000
            return answer(frame)

        self.fault("expired", self.dispatch, double(late))
        send = Mock()
        self.fault("expired", self.dispatch, Binding(DELTA, FEATURES, send))
        send.assert_not_called()

    def test_A07_no_lossy_downgrade(self):
        send = Mock()
        self.fault("incompatible", self.dispatch, Binding(DELTA, FEATURES - {"deadline"}, send))
        send.assert_not_called()

    def test_A08_freshness_is_required(self):
        for stamp in (None, True, 5500, -1, "1000"):
            self.fault("invalid_request", Deadline.from_stamp, 30, stamp, now_ms=5000)

    def test_A09_no_urgency_as_tier(self):
        send = Mock()
        self.fault("incompatible", self.dispatch, Binding(DELTA, FEATURES, send), tier="critical")
        send.assert_not_called()

    def test_A10_text_is_not_a_typed_reply(self):
        peer = Binding(
            DELTA,
            FEATURES,
            lambda frame, timer: run_child(
                [sys.executable, "-c", "print('looks good')"], b"", timer
            ),
        )
        self.fault("invalid_reply", self.dispatch, peer)

    def test_A11_unnegotiated_fields_fail(self):
        self.fault("invalid_reply", self.dispatch, double(lambda f: answer(f, timestamp=1)))

    def test_A12_correlation(self):
        for field, value in (
            ("id", "wrong"),
            ("method", "read/v1"),
            ("attempt", 2),
            ("attempt", True),
        ):
            self.fault(
                "invalid_reply",
                self.dispatch,
                double(lambda f, k=field, v=value: answer(f, **{k: v})),
            )

    def test_A13_valid_failure_is_not_success(self):
        def error(f):
            msg = json.loads(answer(f))
            del msg["result"]
            return dump({**msg, "error": "operation_failed"})

        self.fault("operation_failed", self.dispatch, double(error))

    def test_A14_delta(self):
        self.assertEqual(compare(SAMPLE), EXPECTED)

    def test_A15_order_is_data(self):
        change = {
            "before": [["4", "a"], ["1", "b"], ["2", "c"], ["3", "d"]],
            "after": [["3", "z"], ["5", "q"], ["2", "x"], ["6", "w"]],
        }
        self.assertEqual(
            compare(change), {"added": ["5", "6"], "changed": ["3", "2"], "removed": ["4", "1"]}
        )

    def test_A16_reject_ambiguous_wire_input(self):
        for raw in (
            b'{"before":[],"before":[]}',
            b'"\\ud800"',
            b'"\xff"',
            b"x" * 1_048_577,
            b"NaN",
        ):
            self.fault("invalid_request", parse, raw)
        for before in (
            [["x", "a"], ["x", "b"]],
            [["x" * 257, "a"]],
            [[str(i), "a"] for i in range(257)],
        ):
            self.fault("invalid_request", compare, {"before": before, "after": []})

    def test_A17_scalar_identity(self):
        keys = ["🦊", "\ufffd", "é", "e\u0301"]
        data = {"before": [], "after": [[k, "v"] for k in keys]}
        self.assertEqual(compare(parse(dump(data)))["added"], keys)

    def test_A18_instruction_drift_does_not_replace_mark(self):
        rule = self.root / "AGENTS.md"
        rule.write_text("one")
        token = self.ws.mark(["a.txt"])
        rule.write_text("two")
        result = self.ws.check(token)
        self.assertEqual(result["status"], "drift")
        self.assertEqual(result["guidance"]["changed"], ["AGENTS.md"])
        self.assertEqual(self.ws.check(token[::]), result)
        rule.write_text("one")
        self.assertEqual(self.ws.check(token)["status"], "unchanged")

    def test_A19_no_silent_remark(self):
        token = self.ws.mark(["a.txt"])
        never = Mock(side_effect=AssertionError)
        second = self.base / "second"
        second.mkdir()
        self.assertEqual(Workspace(self.db, second).check(token, never)["status"], "unknown")
        self.assertEqual(self.ws.check(self.key, never)["status"], "unknown")
        (self.root / "AGENTS.md").symlink_to(self.root / "a.txt")
        self.assertEqual(self.ws.check(token, never)["status"], "unknown")
        (self.root / "AGENTS.md").unlink()
        self.ws.retire(token)
        self.assertEqual(self.ws.check(token, never)["status"], "unknown")

    def test_A20_reject_equal_counts_wrong_identity(self):
        token = self.ws.mark(["a.txt"])
        (self.root / "a.txt").write_text("b")
        bad = double(lambda f: answer(f, {"added": [], "changed": ["wrong"], "removed": []}))
        self.assertEqual(self.ws.check(token, bad)["status"], "unknown")
        self.assertEqual(self.ws.check(token)["status"], "drift")
        wrong = dict(EXPECTED, changed=["1"])
        self.fault("unknown", compare, SAMPLE, double(lambda f: answer(f, wrong)))

    def test_A21_matching_snapshot_is_not_approval(self):
        token = self.ws.mark(["a.txt"])
        result = self.ws.check(token, double(lambda f: answer(f, reference(f["input"]))))
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(self.db.counts(), {})

    def test_A22_ambiguous_worker_termination(self):
        token = self.ws.mark(["a.txt"])
        for code in (
            "import os; os.kill(os.getpid(),9)",
            "print('{')",
            "import time; time.sleep(10)",
        ):
            send = Mock(
                side_effect=lambda f, t, program=code: run_child(
                    [sys.executable, "-c", program], b"", t
                )
            )
            res = self.ws.check(token, Binding(DELTA, FEATURES, send), Deadline.after(400))
            self.assertEqual(res["status"], "unknown")
            self.assertEqual(send.call_count, 1)
        self.assertEqual(self.ws.check(token)["status"], "unchanged")

    def test_A23_no_credit_for_a_claim(self):
        self.db.begin(self.key, "cli", "a" * 64)
        self.assertEqual(self.db.counts(), {"running": 1})
        self.db.finish(self.key, "claimed", artifact="f" * 64)
        self.assertEqual(self.db.counts(), {"claimed": 1})

    def test_A24_specific_evidence_and_causality(self):
        self.db.begin(self.key, "cli", "a" * 64)
        self.fault("conflict", self.db.attest, self.key, 1, "f" * 64)
        self.db.finish(self.key, "claimed", artifact="f" * 64)
        self.fault("conflict", self.db.attest, self.key, 2, "f" * 64)
        self.fault("conflict", self.db.attest, self.key, 1, "b" * 64)
        self.assertEqual(self.db.counts(), {"claimed": 1})

    def test_A25_idempotent_delivery(self):
        self.db.begin(self.key, "cli", "a" * 64)
        self.db.finish(self.key, "claimed", artifact="f" * 64)
        self.db.attest(self.key, 1, "f" * 64)
        self.assertFalse(self.db.attest(self.key, 1, "f" * 64))
        self.fault("duplicate", self.db.begin, self.key, "cli", "a" * 64)
        self.fault("conflict", self.db.begin, self.key, "cli", "b" * 64)
        self.fault("conflict", self.db.attest, self.key, 1, "a" * 64)
        self.assertEqual(self.db.counts(), {"attested": 1})

    @unittest.skipUnless(os.getenv("VOX_TEST_WORKER"), "full gate requires the native worker")
    def test_A26_live_swap_observer_and_rollback(self):
        worker = Path(os.environ["VOX_TEST_WORKER"]).absolute()
        candidate = native(worker, hashlib.sha256(worker.read_bytes()).hexdigest(), self.timer)
        token = self.ws.mark(["a.txt"])
        self.db.begin(self.key, "cli", "e" * 64)
        self.db.finish(self.key, "claimed", artifact="c" * 64)
        corpus = [
            SAMPLE,
            {"before": [], "after": []},
            {
                "before": [["α", "💡"], ["β", "a"]],
                "after": [["β", "z"], ["α", "x"], ["\ufffd", "y"]],
            },
        ]
        before = [compare(x) for x in corpus]
        with vox_process(
            self.base / "state", "status", "--watch", stderr=subprocess.DEVNULL
        ) as observer:
            self.assertIn(b"claimed 1", watch_line(observer.stdout))
            self.assertIsNone(observer.poll(), "watcher stopped before candidate checks")
            self.assertEqual([compare(x, candidate) for x in corpus], before)
            self.assertEqual(self.ws.check(token, candidate)["status"], "unchanged")
            self.assertIsNone(observer.poll(), "watcher stopped during candidate checks")
        self.assertEqual(observer.returncode, 130)
        self.assertEqual([compare(x) for x in corpus], before)
        self.assertEqual(self.ws.check(token)["status"], "unchanged")
        self.assertEqual(self.db.counts(), {"claimed": 1})

    def test_A27_server_has_own_grant(self):
        peer = Mock()
        service = Server(allowed=False, peer=peer)
        self.assertIn(DELTA, ALLOW.methods)
        self.fault("denied", service.invoke, SAMPLE)
        peer.send.assert_not_called()

    def test_A28_server_validates_types(self):
        peer = Mock()
        service = Server(allowed=True, peer=peer)
        self.fault("invalid_request", service.invoke, {"before": 42, "after": []})
        peer.send.assert_not_called()

    def test_A29_sliding_window(self):
        clock = Mock(return_value=0.0)
        send = Mock(side_effect=lambda f, t: answer(f))
        service = Server(True, Binding(DELTA, FEATURES, send), quota=2, clock=clock)
        service.invoke(SAMPLE)
        clock.return_value = 0.6
        service.invoke(SAMPLE)
        self.fault("rate_limited", service.invoke, SAMPLE)
        self.assertEqual(send.call_count, 2)
        clock.return_value = 1.0
        self.assertEqual(service.invoke(SAMPLE), EXPECTED)
        self.fault("rate_limited", service.invoke, SAMPLE)

    def test_A30_filter_worker_results_and_diagnostics(self):
        for bad in (
            lambda f: answer(f, dict(EXPECTED, private="DONT_PRINT")),
            lambda f: answer(f, debug="DONT_PRINT"),
            lambda f: "DONT_PRINT",
        ):
            svc = Server(True, double(bad))
            svc.handle(
                {
                    "jsonrpc": "2.0",
                    "method": "initialize",
                    "id": 0,
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                }
            )
            svc.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
            with patch("sys.stderr") as err:
                packet = svc.handle(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "scope_delta", "arguments": SAMPLE},
                    }
                )
                self.assertTrue(packet["result"]["isError"])
                self.assertNotIn("DONT_PRINT", dump(packet) + str(err.mock_calls))

    def test_A31_signal_stops_descendants(self):
        for count, sig in enumerate((signal.SIGTERM, signal.SIGHUP), start=1):
            with self.subTest(signal=sig.name):
                self._check_signal(sig)
                self.assertEqual(self.db.counts(), {"cancelled": count})

    def _check_signal(self, sig):
        ready = self.base / f"child-{sig.name}"
        # The lock keeps the descendant alive until cancellation. Releasing it on
        # any failure also lets both processes exit without signalling a numeric PID.
        code = """
import fcntl, os, sys
child = os.fork()
if child:
    os.waitpid(child, 0)
else:
    with open(sys.argv[1], 'w') as gate:
        print(os.getpid(), file=gate, flush=True)
        fcntl.flock(gate, fcntl.LOCK_EX)
"""
        command = json.dumps([sys.executable, "-c", code, str(ready)])
        with ready.open("w") as gate:
            fcntl.flock(gate, fcntl.LOCK_EX)
            with vox_process(
                self.base / "state",
                "run",
                "--backend",
                "cli",
                "--argv",
                command,
                "--id",
                uuid.uuid4().hex,
                "test",
                stderr=subprocess.PIPE,
            ) as proc:
                end = time.monotonic() + 5
                while not (record := ready.read_text()).endswith("\n"):
                    self.assertIsNone(proc.poll(), "worker exited before readiness")
                    self.assertLess(time.monotonic(), end, "worker did not start")
                    time.sleep(0.01)
                child = os.pidfd_open(int(record))
                self.addCleanup(os.close, child)
                try:
                    self.assertFalse(select.select([child], [], [], 0)[0])
                    proc.send_signal(sig)
                    out, err = proc.communicate(timeout=3)
                    self.assertEqual(proc.returncode, 130, (out, err))
                    self.assertTrue(select.select([child], [], [], 3)[0], "descendant survived")
                finally:
                    fcntl.flock(gate, fcntl.LOCK_UN)
                    self.assertTrue(select.select([child], [], [], 3)[0], "fixture cleanup stalled")

    def test_A32_refuse_uncontained_native(self):
        token = self.ws.mark(["a.txt"])
        item = Path(sys.executable).resolve()
        fingerprint = hashlib.sha256(item.read_bytes()).hexdigest()
        with patch("vox.delta.BWRAP", "/definitely/missing"), patch("subprocess.Popen") as start:
            self.fault("unavailable", native, item, fingerprint, self.timer)
            start.assert_not_called()
        self.assertEqual(self.ws.check(token)["status"], "unchanged")
