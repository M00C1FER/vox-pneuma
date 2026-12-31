"""The ledger may lose a writer, never its idempotency record."""

import fcntl
import os
import select
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from vox.cli import _observer
from vox.contract import Fault, new_id
from vox.state import Store

REQUEST = "a" * 64
ANSWER = "b" * 64


def stage(db, key):
    token = db.mark("work", {"files": {"note": REQUEST}, "guidance": {}})
    db.begin(key, "cli", REQUEST)
    db.propose(key, token, "note", "private replacement\n")


class Schema(unittest.TestCase):
    def test_inconsistent_schema_cannot_publish_half_a_ledger(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = home / "ledger.db"
        path.touch(mode=0o600)
        with closing(sqlite3.connect(path)) as raw:
            raw.execute("CREATE TABLE running_ids(original TEXT)")
            with self.assertRaises(sqlite3.OperationalError), closing(Store(home)):
                pass
            self.assertEqual(
                raw.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                [("running_ids",)],
            )
            raw.execute("DROP TABLE running_ids")
        with closing(Store(home)) as store:
            self.assertEqual(store.counts(), {})
            self.assertFalse(store.conn.in_transaction)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state"
        self.db = self.enterContext(closing(Store(self.home)))
        self.key = new_id()

    def proposals(self):
        return {key for (key,) in self.db.conn.execute("SELECT id FROM proposals")}

    def test_only_the_owner_can_finish_and_close_releases_only_its_runs(self):
        live, done = new_id(), new_id()
        stage(self.db, live)
        stage(self.db, done)
        self.db.finish(done, "claimed", artifact=ANSWER)
        with closing(Store(self.home)) as other:
            stage(other, self.key)
            with self.assertRaisesRegex(Fault, "duplicate"):
                other.begin(live, "cli", REQUEST)
            with self.assertRaisesRegex(Fault, "conflict"):
                other.begin(live, "cli", ANSWER)
            with self.assertRaisesRegex(Fault, "conflict"):
                other.finish(live, "failed")
            self.assertEqual(other.counts(), {"running": 2, "claimed": 1})
        for action in ("status", "report", "history"):
            result = _observer(Namespace(action=action), self.home)
            if action == "history":
                self.assertEqual(result[0]["status"], "running")
            else:
                self.assertEqual(result["running"], 2)
        self.assertEqual(self.proposals(), {live, done, self.key})
        with closing(Store(self.home)) as writer:
            self.assertEqual(writer.counts(), {"running": 1, "claimed": 1, "unknown": 1})
            self.assertEqual(self.proposals(), {live, done})
            self.assertEqual(writer.proposal(done)[2], "private replacement\n")
            with self.assertRaisesRegex(Fault, "duplicate"):
                writer.begin(self.key, "cli", REQUEST)
            with self.assertRaisesRegex(Fault, "conflict"):
                writer.begin(self.key, "cli", ANSWER)
        self.db.finish(live, "cancelled")
        self.assertEqual(self.proposals(), {done})

    def test_finish_between_recovery_read_and_probe_preserves_claim(self):
        stage(self.db, self.key)
        flock = fcntl.flock

        def finish_before_probe(fd, operation):
            self.db.finish(self.key, "claimed", artifact=ANSWER)
            flock(fd, operation)

        with patch("vox.state.fcntl.flock", side_effect=finish_before_probe):
            with closing(Store(self.home)) as peer:
                self.assertEqual(peer.counts(), {"claimed": 1})
                self.assertEqual(peer.proposal(self.key)[2], "private replacement\n")

    def test_prelease_record_is_retained_but_its_replacement_is_discarded(self):
        token = self.db.mark("work", {"files": {"note": REQUEST}, "guidance": {}})
        with self.db.conn as con:
            con.execute(
                "INSERT INTO runs(id,backend,request_hash) VALUES(?,'cli',?)", (self.key, REQUEST)
            )
            con.execute(
                "INSERT INTO proposals(id,token,path,replacement) VALUES(?,?,'note','private')",
                (self.key, token),
            )
        with closing(Store(self.home)) as peer:
            self.assertEqual(peer.counts(), {"unknown": 1})
            self.assertFalse(self.proposals())
            with self.assertRaisesRegex(Fault, "duplicate"):
                peer.begin(self.key, "cli", REQUEST)

    def test_replaced_lock_is_not_evidence_of_a_dead_writer(self):
        stage(self.db, self.key)
        (lease,) = self.home.glob("*.lock")
        lease.rename(self.home / "original")
        lease.touch(mode=0o600)
        with self.assertRaisesRegex(Fault, "unsafe_state"):
            with closing(Store(self.home)):
                pass
        self.assertEqual(self.db.counts(), {"running": 1})
        self.assertEqual(self.proposals(), {self.key})
        self.db.finish(self.key, "cancelled")

    def test_other_process_is_live_until_killed(self):
        script = """
import sys
from pathlib import Path
from vox.state import Store
db = Store(Path(sys.argv[1]))
key = sys.argv[2]
token = db.mark('work', {'files': {'note': 'a' * 64}, 'guidance': {}})
db.begin(key, 'cli', 'a' * 64)
db.propose(key, token, 'note', 'private replacement\\n')
print('ready', flush=True)
sys.stdin.read()
"""
        with subprocess.Popen(
            [sys.executable, "-c", script, str(self.home), self.key],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as worker:
            try:
                self.assertTrue(select.select([worker.stdout], [], [], 10)[0])
                self.assertEqual(worker.stdout.readline(), b"ready\n")
                with closing(Store(self.home)) as peer:
                    self.assertEqual(peer.counts(), {"running": 1})
                    self.assertEqual(self.proposals(), {self.key})
            finally:
                worker.kill()
                worker.wait(timeout=5)
        self.assertEqual(self.db.counts(), {"running": 1})
        with closing(Store(self.home)) as peer:
            self.assertEqual(peer.counts(), {"unknown": 1})
            self.assertFalse(self.proposals())
            with self.assertRaisesRegex(Fault, "duplicate"):
                peer.begin(self.key, "cli", REQUEST)

    def contend(self, release):
        stage(self.db, self.key)
        self.db.conn.execute("PRAGMA busy_timeout=1")
        with closing(sqlite3.connect(self.home / "ledger.db")) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            starts = []

            def trace(sql):
                if sql == "BEGIN EXCLUSIVE":
                    starts.append(sql)
                    if release and len(starts) == 2:
                        blocker.rollback()

            self.db.conn.set_trace_callback(trace)
            try:
                with self.assertRaises(sqlite3.OperationalError) as error:
                    self.db.finish(self.key, "claimed", artifact=ANSWER)
                self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                self.assertEqual(len(starts), 2)
            finally:
                self.db.conn.set_trace_callback(None)
                blocker.rollback()
        self.assertFalse(self.db.conn.in_transaction)

    def test_lock_released_during_cleanup_never_retries_a_claim(self):
        self.contend(release=True)
        self.assertEqual(self.db.counts(), {"unknown": 1})
        self.assertFalse(self.proposals())
        with self.assertRaisesRegex(Fault, "conflict"):
            self.db.attest(self.key, 1, ANSWER)

    def test_lock_held_past_both_waits_recovers_on_next_writable_open(self):
        self.contend(release=False)
        self.assertEqual(self.proposals(), {self.key})
        with self.assertRaisesRegex(Fault, "conflict"):
            self.db.finish(self.key, "claimed", artifact=ANSWER)
        with closing(Store(self.home)) as peer:
            self.assertEqual(peer.counts(), {"unknown": 1})
            self.assertFalse(self.proposals())
            with self.assertRaisesRegex(Fault, "duplicate"):
                peer.begin(self.key, "cli", REQUEST)

    def test_long_lived_writer_reclaims_a_failed_slot_before_reuse(self):
        self.contend(release=False)
        key = new_id()
        self.db.begin(key, "cli", REQUEST)
        self.assertEqual(self.db.counts(), {"unknown": 1, "running": 1})
        self.assertFalse(self.proposals())
        self.assertEqual(len(list(self.home.glob("*.lock"))), 1)
        self.db.finish(key, "failed")

    def test_failed_proposal_deletion_rolls_back_the_disposition(self):
        stage(self.db, self.key)
        self.db.conn.execute("""CREATE TEMP TRIGGER refuse BEFORE DELETE ON proposals
            BEGIN SELECT RAISE(ABORT, 'delete failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.finish(self.key, "failed")
        self.assertEqual(self.db.counts(), {"running": 1})
        self.assertEqual(self.proposals(), {self.key})
        with closing(Store(self.home)) as peer:
            self.assertEqual(peer.counts(), {"unknown": 1})
            self.assertFalse(self.proposals())

    def test_lease_files_are_private_and_reused_not_unlinked(self):
        self.db.begin(self.key, "cli", REQUEST)
        (lease,) = self.home.glob("*.lock")
        info = lease.lstat()
        self.assertTrue(lease.is_file())
        self.assertEqual(info.st_mode & 0o077, 0)
        self.assertEqual(info.st_nlink, 1)
        self.db.finish(self.key, "failed")
        for _ in range(5):
            key = new_id()
            self.db.begin(key, "cli", REQUEST)
            self.db.finish(key, "failed")
        self.assertEqual(list(self.home.glob("*.lock")), [lease])
        self.assertTrue(os.path.samestat(lease.lstat(), info))
        lease.unlink()
        lease.symlink_to(self.home / "ledger.db")
        with self.assertRaisesRegex(Fault, "unsafe_state"):
            self.db.begin(new_id(), "cli", REQUEST)
        self.assertNotIn("running", self.db.counts())

    def test_attestation_bounds_are_checked_before_sql(self):
        class NotExact(int):
            pass

        self.db.begin(self.key, "cli", REQUEST)
        self.db.finish(self.key, "claimed", artifact=ANSWER)
        statements = []
        self.db.conn.set_trace_callback(statements.append)
        try:
            for value in (None, True, False, NotExact(1), 1.0, "1", -1, 0, 101, 1 << 100):
                with self.subTest(value=value), self.assertRaisesRegex(Fault, "invalid_request"):
                    self.db.attest(self.key, value, ANSWER)
            self.assertEqual(statements, [])
        finally:
            self.db.conn.set_trace_callback(None)
        with self.assertRaisesRegex(Fault, "conflict"):
            self.db.attest(self.key, 100, ANSWER)
        self.assertTrue(self.db.attest(self.key, 1, ANSWER))
        self.assertFalse(self.db.attest(self.key, 1, ANSWER))
