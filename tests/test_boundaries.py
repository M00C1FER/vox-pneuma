"""Regression probes for untrusted boundaries beyond the numbered contract gates."""

import concurrent.futures
import errno
import os
import random
import stat
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from vox.contract import Binding, Deadline, Fault, digest, dump, new_id, parse
from vox.delta import DELTA, FEATURES, compare, native
from vox.process import run_child
from vox.server import Server
from vox.state import Store
from vox.workspace import Workspace


class Inputs(unittest.TestCase):
    def test_wire(self):
        for raw in [
            b'"\\uD800"',
            b'{"a":{"i":4,"\\u0069":3}}',
            b'{"a":1e500}',
            b"\xff",
            b"{}{}",
            b"[" * 50 + b"]" * 50,
        ]:
            with self.assertRaises(Fault):
                parse(raw)
        self.assertEqual(parse(b'"\\ud83d\\udc08"'), "🐈")

    def test_mcp_requires_handshake(self):
        svc = Server(True)
        frame = {"jsonrpc": "2.0", "method": "tools/list", "id": 1}
        self.assertIn("error", svc.handle(frame))
        self.assertIn("error", svc.handle(dict(frame, id=True)))
        self.assertIsNone(svc.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIn("error", svc.handle(frame))
        self.assertEqual(svc.handle(dict(frame, method="ping"))["result"], {})

    def test_wrong_sha_never_executes(self):
        if not os.path.exists("/usr/bin/bwrap"):
            self.skipTest("requires bubblewrap")
        with self.assertRaisesRegex(Fault, "incompatible"):
            native(Path(sys.executable).resolve(), "f" * 64, Deadline.after(1000))

    def test_no_success_after_stdout_closed(self):
        start = time.monotonic()
        with self.assertRaisesRegex(Fault, "expired"):
            run_child(
                [sys.executable, "-c", "import time,os;os.close(1);time.sleep(5)"],
                b"",
                Deadline.after(200),
            )
        self.assertLess(time.monotonic() - start, 3)

    def test_full_duplex_and_nonzero(self):
        data = b"x" * 170000
        reply = run_child(
            [
                sys.executable,
                "-c",
                'import sys;sys.stdout.write("y"*140000);sys.stdout.flush();print(len(sys.stdin.buffer.read()))',
            ],
            data,
            Deadline.after(5000),
        )
        self.assertEqual(reply, b"y" * 140000 + b"170000\n")
        with self.assertRaisesRegex(Fault, "operation_failed"):
            run_child([sys.executable, "-c", 'print("ok");exit(2)'], b"", Deadline.after(5000))

    @unittest.skipUnless(os.getenv("VOX_TEST_WORKER"), "native matrix")
    def test_generated_native_agreement(self):
        path = Path(os.environ["VOX_TEST_WORKER"]).resolve()
        peer = native(path, digest(path.read_bytes()), Deadline.after(5000))
        rng = random.Random(404)
        keys = ["k" + str(i) + " 🦊" for i in range(290)]

        def make(size):
            return [[k, str(rng.randrange(3))] for k in rng.sample(keys, size)]

        for i in (0, 1, 5, 80, 256, 128, 200, 4):
            data = {"before": make(i), "after": make(256 - i)}
            self.assertEqual(compare(data, peer), compare(data))


class Files(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.root = self.base / "project"
        self.root.mkdir()
        self.db = Store(self.base / "state")
        self.addCleanup(self.db.close)
        self.ws = Workspace(self.db, self.root)
        (self.root / "dir").mkdir()
        self.path = self.root / "dir/source"
        self.path.write_text("Z\n")

    def test_reject_links_devices_dot_segments_and_unrelated_files(self):
        (self.root / "link").symlink_to(self.path)
        (self.root / "linked-dir").symlink_to(self.path.parent)
        os.mkfifo(self.root / "pipe")
        for name in (
            "link",
            "linked-dir/source",
            "pipe",
            "dir/../dir/source",
            ".env",
            "dir//source",
            "/etc/os-release",
            "dir/source\t",
        ):
            with self.assertRaises(Fault, msg=name):
                self.ws.mark([name])
        token = self.ws.mark(["dir/source"])
        (self.root / "private").write_text("unselected")
        with self.assertRaisesRegex(Fault, "denied"):
            self.ws.read(token, "private")
        os.link(self.path, self.root / "alias")
        self.assertEqual(self.ws.check(token)["status"], "unknown")
        with self.assertRaises(Fault):
            self.ws.mark(["dir/source"])

    def test_sensitive_values_not_in_peer_frames(self):
        token = self.ws.mark(["dir/source"])
        values = []

        def observe(f, t):
            values.append(dump(f))
            return dump(
                {
                    "id": f["id"],
                    "method": f["method"],
                    "attempt": f["attempt"],
                    "result": compare(f["input"]),
                }
            )

        peer = Binding(DELTA, FEATURES, observe)
        (self.root / "dir/AGENTS.md").write_text("private-rule")
        self.assertEqual(self.ws.check(token, peer)["guidance"]["added"], ["dir/AGENTS.md"])
        self.assertEqual(len(values), 2)
        for value in (
            "dir/source",
            "AGENTS.md",
            "private-rule",
            digest(b"Z\n"),
            digest(b"private-rule"),
        ):
            self.assertNotIn(value, "".join(values))
        (self.root / "dir/AGENTS.md").unlink()
        self.path.unlink()
        self.assertEqual(self.ws.check(token, peer)["files"]["removed"], ["dir/source"])

    def test_guidance_lookup_beyond_selected_path_limit(self):
        directory = "d" * 238
        folder = self.root / directory
        folder.mkdir()
        (folder / "x").write_text("X\n")
        rule = folder / "AGENTS.md"
        rule.write_text("one")
        token = self.ws.mark([directory + "/x"])
        self.assertEqual(self.ws.read(token, directory + "/x"), "X\n")
        rule.write_text("two")
        self.assertEqual(self.ws.check(token)["guidance"]["changed"], [directory + "/AGENTS.md"])
        with self.assertRaisesRegex(Fault, "invalid_request"):
            self.ws.mark([directory + "/xx"])

    def test_private_root_and_descendants_reject_old_receipts(self):
        child = self.db.home / "nested"
        child.mkdir()
        private = self.db.home
        alias = self.base / "STATE"
        real_stat = os.stat

        def alias_stat(path, *args, **kwargs):
            return real_stat(private if path in (alias, str(alias)) else path, *args, **kwargs)

        for root in (private, child):
            with (
                self.subTest(root=root.name),
                patch.object(self.db, "home", alias),
                patch("vox.workspace.os.stat", alias_stat),
            ):
                (root / "source").write_bytes(b"private")
                ws = Workspace(self.db, root)
                token = self.db.mark(
                    ws.identity, {"files": {"source": digest(b"private")}, "guidance": {}}
                )
                with self.assertRaisesRegex(Fault, "denied"):
                    ws.mark(["source"])
                self.assertEqual(ws.check(token), {"status": "unknown"})
                with self.assertRaisesRegex(Fault, "unknown"):
                    ws.read(token, "source")

    def _check_alias(self, spelling, target):
        # Simulate another spelling opening the same inode without creating a link.
        key, token, approval = self._reviewed()
        files = self.ws.ready(token)
        real_open = os.open

        def alias(name, *args, **kwargs):
            return real_open(target if name == spelling else name, *args, **kwargs)

        with (
            patch("vox.workspace.os.open", alias),
            patch("vox.workspace.os.pread", side_effect=AssertionError),
        ):
            with self.assertRaisesRegex(Fault, "denied"):
                self.ws.mark(["dir/source"])
            self.assertEqual(self.ws.check(token), {"status": "unknown"})
            # The alias can appear after validation or review, before the next open.
            with (
                patch.object(self.ws, "ready", return_value=files),
                self.assertRaisesRegex(Fault, "denied"),
            ):
                self.ws.read(token, "dir/source")
            with (
                patch.object(self.ws, "review", return_value={"approval": approval}),
                self.assertRaisesRegex(Fault, "denied"),
            ):
                self.ws.apply(key, approval)
        self.assertEqual(self.db.proposal(key)[0], token)

    def test_private_traversal_alias(self):
        (self.db.home / "source").write_bytes(self.path.read_bytes())
        self._check_alias("dir", self.db.home)

    def test_guidance_alias_with_identical_bytes(self):
        self.path.with_name("AGENTS.md").write_bytes(self.path.read_bytes())
        self._check_alias("source", "AGENTS.md")

    def test_single_winner(self):
        key = new_id()

        def compete(i):
            other = Store(self.db.home)
            try:
                other.begin(key, "cli", "0" * 64)
                return "won"
            except Fault as exc:
                return exc.code
            finally:
                other.close()

        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            states = list(pool.map(compete, range(8)))
        self.assertEqual(states.count("won"), 1)
        self.assertEqual(states.count("duplicate"), 7)

    def test_untrusted_db(self):
        bad = self.base / "bad"
        bad.mkdir(mode=0o700)
        (bad / "ledger.db").symlink_to(self.db.home / "ledger.db")
        with self.assertRaisesRegex(Fault, "unsafe_state"):
            Store(bad)

    def _reviewed(self, token=None, path="dir/source"):
        key = new_id()
        if token is None:
            token = self.ws.mark([path])
        self.db.begin(key, "cli", "a" * 64)
        self.ws.propose(key, token, path, "new\n")
        self.db.finish(key, "claimed", artifact="f" * 64)
        return key, token, self.ws.review(key)["approval"]

    def test_apply_serializes_different_targets_on_one_receipt(self):
        other_path = self.root / "other"
        other_path.write_text("B\n")
        token = self.ws.mark(["dir/source", "other"])
        first, _, approval = self._reviewed(token)
        second, _, other_approval = self._reviewed(token, "other")
        other_db = Store(self.db.home)
        self.addCleanup(other_db.close)
        other = Workspace(other_db, self.root)
        consume = self.db.consume

        def interleave(key):
            # The first apply has passed its final receipt check but has not renamed yet.
            with self.assertRaisesRegex(Fault, "conflict"):
                other.apply(second, other_approval)
            consume(key)

        with patch.object(self.db, "consume", side_effect=interleave) as pending:
            self.ws.apply(first, approval)
        pending.assert_called_once_with(first)
        with self.assertRaisesRegex(Fault, "drift"):
            other.apply(second, other_approval)
        self.assertEqual(other_db.proposal(second)[0], token)
        self.assertEqual(self.path.read_text(), "new\n")
        self.assertEqual(other_path.read_text(), "B\n")

    def test_stale_and_retired_proposals(self):
        key, token, approved = self._reviewed()
        self.ws.retire(token)
        with self.assertRaises(Fault):
            self.ws.apply(key, approved)
        self.assertEqual(self.path.read_text(), "Z\n")

    def test_source_changed_after_review(self):
        key, token, approval = self._reviewed()
        self.path.write_text("edited\n")
        with self.assertRaisesRegex(Fault, "drift"):
            self.ws.apply(key, approval)
        self.assertEqual(self.path.read_text(), "edited\n")
        self.assertEqual(self.db.proposal(key)[0], token)

    def test_guidance_added_removed_or_changed_after_review(self):
        rule = self.path.with_name("AGENTS.md")
        for before, after in ((None, "one"), ("one", None), ("one", "two")):
            with self.subTest(before=before, after=after):
                if before is not None:
                    rule.write_text(before)
                key, token, approval = self._reviewed()
                if after is None:
                    rule.unlink()
                else:
                    rule.write_text(after)
                with self.assertRaisesRegex(Fault, "drift"):
                    self.ws.apply(key, approval)
                self.assertEqual(self.path.read_text(), "Z\n")
                self.assertEqual(self.db.proposal(key)[0], token)

    def test_wrong_approval_does_not_consume_and_success_cannot_replay(self):
        key, token, approval = self._reviewed()
        with self.assertRaisesRegex(Fault, "denied"):
            self.ws.apply(key, "wrong")
        self.assertEqual(self.path.read_text(), "Z\n")
        self.assertEqual(self.db.proposal(key)[0], token)
        self.ws.apply(key, approval)
        self.assertEqual(self.path.read_text(), "new\n")
        self.path.write_text("Z\n")
        with self.assertRaisesRegex(Fault, "unknown"):
            self.ws.apply(key, approval)
        self.assertEqual(self.path.read_text(), "Z\n")

    def test_inherited_named_user_acl_rejected_before_chmod(self):
        self.path.chmod(0o640)
        key, token, approval = self._reviewed()
        # Linux POSIX ACL v2: owner, named reader, group, mask, other.
        unset = 0xFFFFFFFF
        entries = (
            (1, 7, unset),
            (2, 4, os.geteuid() ^ 1),
            (4, 0, unset),
            (16, 4, unset),
            (32, 0, unset),
        )
        acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *entry) for entry in entries)
        try:
            os.setxattr(self.path.parent, "system.posix_acl_default", acl)
        except OSError as exc:
            if exc.errno == errno.EOPNOTSUPP:
                self.skipTest("filesystem does not support POSIX ACLs")
            raise
        with (
            patch("vox.workspace.os.fchmod") as chmod,
            self.assertRaisesRegex(Fault, "unsafe_file"),
        ):
            self.ws.apply(key, approval)
        chmod.assert_not_called()
        self.assertEqual(self.path.read_text(), "Z\n")
        self.assertFalse(list(self.path.parent.glob(".vox-*")))
        self.assertEqual(self.db.proposal(key)[0], token)

    def test_temp_xattr_added_after_chmod_prevents_replacement(self):
        key, token, approval = self._reviewed()
        synced = set()

        def attrs(fd):
            return ["user.unexpected"] if fd in synced else []

        with (
            patch("vox.workspace.os.fsync", synced.add),
            patch("vox.workspace.os.listxattr", attrs),
            self.assertRaisesRegex(Fault, "unsafe_file"),
        ):
            self.ws.apply(key, approval)
        self.assertEqual(self.path.read_text(), "Z\n")
        self.assertFalse(list(self.path.parent.glob(".vox-*")))
        self.assertEqual(self.db.proposal(key)[0], token)

    def test_rename_failure_consumes_without_replay(self):
        key, _, approval = self._reviewed()

        def fail_rename(*args, **kwargs):
            with self.assertRaisesRegex(Fault, "unknown"):
                self.db.proposal(key)
            raise OSError

        with patch("vox.workspace.os.replace", fail_rename), self.assertRaises(Fault) as failure:
            self.ws.apply(key, approval)
        self.assertEqual(failure.exception.code, "operation_failed")
        self.assertIn("rename failed", failure.exception.hint.lower())
        self.assertIn("inspect the file before retrying", failure.exception.hint.lower())
        self.assertEqual(self.path.read_text(), "Z\n")
        self.assertFalse(list(self.path.parent.glob(".vox-*")))
        with self.assertRaisesRegex(Fault, "unknown"):
            self.ws.apply(key, approval)

    def test_directory_fsync_failure_reports_replacement(self):
        key, _, approval = self._reviewed()
        fsync = os.fsync

        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError
            fsync(fd)

        with patch("vox.workspace.os.fsync", fail_directory), self.assertRaises(Fault) as failure:
            self.ws.apply(key, approval)
        self.assertEqual(failure.exception.code, "unknown")
        self.assertIn("replaced", failure.exception.hint.lower())
        self.assertIn("directory sync failed", failure.exception.hint.lower())
        self.assertIn("inspect the file before retrying", failure.exception.hint.lower())
        self.assertEqual(self.path.read_text(), "new\n")
        with self.assertRaisesRegex(Fault, "unknown"):
            self.ws.apply(key, approval)
