"""One local writer of run state. A reply is a claim, not an attestation."""

from __future__ import annotations

import fcntl
import os
import re
import sqlite3
import stat
from contextlib import suppress
from itertools import count
from pathlib import Path

from .clients import CLIENTS
from .contract import Fault, dump, new_id, parse, valid_id

DDL = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, backend TEXT NOT NULL, request_hash TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, attempt INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'running', artifact TEXT, steps INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER, output_tokens INTEGER
);
CREATE INDEX IF NOT EXISTS running_ids ON runs(status,id) WHERE status='running';
CREATE TABLE IF NOT EXISTS leases (
    slot INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE REFERENCES runs(id), inode TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    token TEXT PRIMARY KEY, root TEXT NOT NULL, manifest TEXT NOT NULL, retired INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY REFERENCES runs(id), token TEXT NOT NULL REFERENCES snapshots(token),
    path TEXT NOT NULL, replacement TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0
);
COMMIT;
"""


def private_home(path: Path):
    if not path.is_absolute() or path.is_symlink():
        raise Fault("unsafe_state", "Use a private, absolute VOX_HOME directory.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise Fault("unsafe_state", "VOX_HOME must be owner-only (0700).")
    return path


def _check_private(info):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or info.st_nlink != 1
    ):
        raise Fault("unsafe_state", "Use an owner-only regular file (0600), not a link.")


def private_file(path):
    _check_private(path.lstat())


def _create(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    except FileExistsError:
        return False
    os.close(fd)
    return True


def _lease(home, slot, inode):
    # Never unlink a slot: every contender must lock the same inode, even in one process.
    path = home / f"run-{slot}.lock"
    created = inode is None and _create(path)
    try:
        private_file(path)
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        raise Fault("unsafe_state") from None
    lease = os.fdopen(fd, "r+b", buffering=0)
    try:
        info = os.fstat(fd)
        _check_private(info)
        if inode is not None and str(info.st_ino) != inode:
            raise Fault("unsafe_state")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lease.close()
        if created:  # Only this SQLite writer can create or assign a new slot.
            raise
        return None
    except BaseException:
        lease.close()
        raise
    return lease


def _record(con, key, status, artifact=None, steps=0, usage=(None, None)):
    row = con.execute(
        """UPDATE runs SET status=?,artifact=?,steps=?,input_tokens=?,output_tokens=?
            WHERE id=? AND status='running' """,
        (status, artifact, steps, *usage, key),
    )
    if not row.rowcount:
        return False
    con.execute("DELETE FROM leases WHERE id=?", (key,))
    if status != "claimed":
        con.execute("DELETE FROM proposals WHERE id=?", (key,))
    return True


def _hash(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value)


class Store:
    def __init__(self, home: Path):
        self.home = private_home(home)
        path = self.home / "ledger.db"
        _create(path)
        private_file(path)
        self._leases = {}
        self.conn = sqlite3.connect(path, timeout=2)
        try:
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA trusted_schema=OFF")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA secure_delete=ON")
            self.conn.executescript(DDL)
            self._recover()
        except BaseException:
            self.conn.close()
            raise

    def _recover(self):
        # Snapshot only running IDs. A concurrent finish can win after the read;
        # _record checks the disposition again before removing any proposal.
        with self.conn as con:
            rows = con.execute(
                "SELECT id,slot,inode FROM runs LEFT JOIN leases USING(id) WHERE status='running'"
            ).fetchall()
            for key, slot, inode in rows:
                if slot is None:  # Pre-lease ledger.
                    _record(con, key, "unknown")
                    continue
                lease = _lease(self.home, slot, inode)
                if lease is not None:
                    with lease:
                        _record(con, key, "unknown")

    def _reserve(self):
        # Under BEGIN IMMEDIATE, reuse the first unlocked slot. Its previous
        # owner may have died since this Store opened (e.g. during a long chat).
        for slot in count():
            row = self.conn.execute("SELECT id,inode FROM leases WHERE slot=?", (slot,)).fetchone()
            previous, inode = row or (None, None)
            lease = _lease(self.home, slot, inode)
            if lease is not None:
                return slot, lease, previous

    def close(self):
        self.conn.close()
        for lease in self._leases.values():
            lease.close()
        self._leases.clear()

    def begin(self, key, backend, request_hash):
        if (
            not valid_id(key)
            or not _hash(request_hash)
            or backend not in ("cli", "ollama", "openai", "demo", *CLIENTS)
        ):
            raise Fault("invalid_request", "Run IDs are 32 lowercase hexadecimal characters.")
        lease = None
        try:
            with self.conn as con:
                con.execute("BEGIN IMMEDIATE")
                prior = con.execute(
                    "SELECT request_hash,backend FROM runs WHERE id=?", (key,)
                ).fetchone()
                if prior:
                    raise Fault(
                        "duplicate" if tuple(prior) == (request_hash, backend) else "conflict",
                        "Use a fresh ID for a new request. No retry performed.",
                    )
                slot, lease, previous = self._reserve()
                if previous is not None:
                    _record(con, previous, "unknown")
                con.execute(
                    "INSERT INTO runs(id,backend,request_hash) VALUES(?,?,?)",
                    (key, backend, request_hash),
                )
                con.execute(
                    "INSERT INTO leases(slot,id,inode) VALUES(?,?,?)",
                    (slot, key, str(os.fstat(lease.fileno()).st_ino)),
                )
            self._leases[key] = lease
        except BaseException:
            if lease is not None:
                lease.close()
            raise

    def finish(self, key, status, *, artifact=None, steps=0, usage=(None, None)):
        if status not in ("claimed", "failed", "cancelled", "unknown") or (
            status == "claimed" and not _hash(artifact)
        ):
            raise Fault("invalid_request")
        if key not in self._leases:
            raise Fault("conflict")
        with self._leases.pop(key):
            try:
                with self.conn as con:
                    con.execute("BEGIN EXCLUSIVE")
                    if not _record(con, key, status, artifact, steps, usage):
                        raise Fault("conflict")
            except sqlite3.OperationalError as exc:
                # One extra busy timeout for cleanup only. Never retry the claim
                # or report success, even if the cleanup transaction commits.
                code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
                if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    with suppress(sqlite3.Error), self.conn as con:
                        con.execute("BEGIN EXCLUSIVE")
                        _record(con, key, "unknown")
                raise

    def attest(self, key, attempt, artifact):
        if type(attempt) is not int or not 1 <= attempt <= 100 or not _hash(artifact):
            raise Fault("invalid_request")
        with self.conn as con:
            params = (key, attempt, artifact)
            row = con.execute(
                "UPDATE runs SET status='attested' WHERE id=? AND attempt=? AND artifact=? AND status='claimed'",
                params,
            )
            if row.rowcount:
                return True
            if con.execute(
                "SELECT 1 FROM runs WHERE id=? AND attempt=? AND artifact=? AND status='attested'",
                params,
            ).fetchone():
                return False
            raise Fault("conflict", "No matching claimed answer for this run and attempt.")

    def counts(self):
        return dict(
            self.conn.execute("SELECT status,count(*) FROM runs GROUP BY status ORDER BY status")
        )

    def history(self):
        return [
            dict(row)
            for row in self.conn.execute(
                "SELECT id,created,backend,attempt,status,steps,input_tokens,output_tokens FROM runs ORDER BY rowid DESC LIMIT 50"
            )
        ]

    def mark(self, root, manifest):
        token = new_id()
        with self.conn as con:
            con.execute(
                "INSERT INTO snapshots(token,root,manifest) VALUES(?,?,?)",
                (token, root, dump(manifest)),
            )
        return token

    def get(self, root, token):
        if not valid_id(token):
            raise Fault("unknown")
        row = self.conn.execute(
            "SELECT manifest FROM snapshots WHERE token=? AND root=? AND retired=0", (token, root)
        ).fetchone()
        if not row:
            raise Fault("unknown", "Use an active receipt in its original workspace.")
        obj = parse(row[0], "unknown")
        if not isinstance(obj, dict) or set(obj) != {"files", "guidance"}:
            raise Fault("unknown")
        for side in obj.values():
            if (
                not isinstance(side, dict)
                or len(side) > 256
                or not all(_hash(v) for v in side.values())
            ):
                raise Fault("unknown")
        if not obj["files"]:
            raise Fault("unknown")
        return obj

    def retire(self, root, token):
        with self.conn as con:
            row = con.execute(
                "UPDATE snapshots SET retired=1 WHERE token=? AND root=? AND retired=0",
                (token, root),
            )
            if not row.rowcount:
                raise Fault("unknown")
            con.execute("DELETE FROM proposals WHERE token=?", (token,))

    def propose(self, key, token, path, text):
        if key not in self._leases:
            raise Fault("conflict")
        with self.conn as con:
            row = con.execute(
                """INSERT OR IGNORE INTO proposals(id,token,path,replacement)
                SELECT id,token,?,? FROM runs,snapshots WHERE runs.id=? AND snapshots.token=?
                AND runs.status='running' AND snapshots.retired=0""",
                (path, text, key, token),
            )
            if not row.rowcount:
                raise Fault("conflict", "Only one proposal is allowed per run.")

    def proposal(self, key):
        row = self.conn.execute(
            """SELECT token,path,replacement FROM proposals JOIN runs USING(id)
            WHERE id=? AND used=0 AND status IN ('claimed','attested')""",
            (key,),
        ).fetchone()
        if not row:
            raise Fault("unknown", "No open proposal for this run.")
        return tuple(row)

    def consume(self, key):
        with self.conn as con:
            row = con.execute(
                "UPDATE proposals SET used=1,replacement='' WHERE id=? AND used=0", (key,)
            )
            if row.rowcount != 1:
                raise Fault("conflict")
