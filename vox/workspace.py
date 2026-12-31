"""Explicit file receipts, instruction drift, and user-reviewed replacements."""

from __future__ import annotations

import difflib
import fcntl
import os
import stat
from contextlib import contextmanager, suppress
from pathlib import Path

from .contract import Deadline, Fault, digest, dump, new_id
from .delta import compare

MAX_FILE = 65536
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


def parts(path, *, guidance=False):
    limit = 256 if guidance else 240
    if (
        not isinstance(path, str)
        or not path
        or not path.isprintable()
        or len(path.encode()) > limit
    ):
        raise Fault("invalid_request", f"Use a printable relative path up to {limit} bytes.")
    pieces = path.split("/")
    if len(pieces) > 16 or any(not s or s.startswith(".") or s != s.strip() for s in pieces):
        raise Fault("denied", "No hidden paths, empty segments or parent traversal.")
    if (pieces[-1] == "AGENTS.md") != guidance:
        raise Fault("denied", "AGENTS.md is tracked automatically as guidance.")
    return pieces


def _rules(paths):
    names = set()
    for path in paths:
        chain = parts(path)
        for i in range(len(chain)):
            names.add("/".join([*chain[:i], "AGENTS.md"]))
    if len(names) > 256 or any(len(s.encode()) > 256 for s in names):
        raise Fault("limit")
    return sorted(names)


def _regular(fd):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
        raise Fault("unsafe_file", "Use a single-link regular file up to 64 KiB.")
    return info


def _replacement_stat(fd, original):
    info = _regular(fd)
    if info.st_uid != original.st_uid or info.st_gid != original.st_gid or os.listxattr(fd):
        raise Fault(
            "unsafe_file", "Replacement must keep ownership and have no extended attributes."
        )
    return info


def read_fd(fd):
    info = _regular(fd)
    data = os.pread(fd, MAX_FILE + 1, 0)
    after = os.fstat(fd)
    if (
        len(data) != info.st_size
        or info.st_mtime_ns != after.st_mtime_ns
        or info.st_ctime_ns != after.st_ctime_ns
    ):
        raise Fault("drift")
    return data


def _text(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise Fault("unsafe_file") from None
    if any(not (x.isprintable() or x in "\n\t") for x in text):
        raise Fault("unsafe_file", "Tools support printable UTF-8 text with LF endings and tabs.")
    return text


class Workspace:
    def __init__(self, db, root=None):
        self.db = db
        self.root = Path.cwd() if root is None else Path(root).resolve(strict=True)
        st = self.root.stat()
        self.identity = dump([str(self.root), st.st_dev, st.st_ino])
        self._private = db.home.stat()
        self._under_private = any(
            os.path.samestat(p.stat(), self._private) for p in self.root.parents
        )

    def _public_stat(self, fd):
        info = os.fstat(fd)
        if self._under_private or os.path.samestat(info, self._private):
            raise Fault("denied")
        return info

    def _verify_root(self, fd):
        st = self._public_stat(fd)
        if dump([str(self.root), st.st_dev, st.st_ino]) != self.identity:
            raise Fault("unknown")

    @contextmanager
    def parent(self, path, *, guidance=False):
        chain = parts(path, guidance=guidance)
        fd = os.open(self.root, DIR)
        try:
            self._verify_root(fd)
            for directory in chain[:-1]:
                next_fd = os.open(directory, DIR, dir_fd=fd)
                os.close(fd)
                fd = next_fd
                self._public_stat(fd)
            yield fd, chain[-1]
        finally:
            os.close(fd)

    @contextmanager
    def _open(self, path, *, guidance=False):
        with self.parent(path, guidance=guidance) as (parent, name):
            fd = os.open(name, READ, dir_fd=parent)
            try:
                info = self._public_stat(fd)
                if not guidance:
                    with suppress(FileNotFoundError):
                        rule = os.stat("AGENTS.md", dir_fd=parent, follow_symlinks=False)
                        if os.path.samestat(info, rule):
                            raise Fault("denied", "AGENTS.md is tracked automatically as guidance.")
                yield parent, name, fd
            finally:
                os.close(fd)

    def _read(self, path, *, guidance=False):
        with self._open(path, guidance=guidance) as (_, _, fd):
            return read_fd(fd)

    def _hashes(self, names, allow_missing, *, guidance=False):
        out = {}
        for name in sorted(names):
            try:
                raw = self._read(name, guidance=guidance)
            except FileNotFoundError:
                if allow_missing:
                    continue
                raise Fault("unknown", "A selected file is missing.") from None
            except OSError:
                raise Fault("unsafe_file") from None
            out[name] = digest(raw)
        return out

    def mark(self, paths):
        if not 1 <= len(paths) <= 32 or len(set(paths)) != len(paths):
            raise Fault("invalid_request")
        rules = _rules(paths)
        current = {
            "files": self._hashes(paths, False),
            "guidance": self._hashes(rules, True, guidance=True),
        }
        return self.db.mark(self.identity, current)

    def retire(self, token):
        self.db.retire(self.identity, token)

    def check(self, token, peer=None, timer=None):
        timer = timer or Deadline.after(5000)
        try:
            old = self.db.get(self.identity, token)
            rules = _rules(old["files"])
            if len(old["files"]) > 32 or not set(old["guidance"]).issubset(rules):
                raise Fault("unknown")
            fresh = {
                "files": self._hashes(old["files"], True),
                "guidance": self._hashes(rules, True, guidance=True),
            }
            diffs = {}
            for side in ("files", "guidance"):
                # Independently opaque keys and values, even for an in-process peer.
                labels = sorted(set(old[side]) | set(fresh[side]))
                aliases = {key: str(i) for i, key in enumerate(labels, 1)}

                versions = {}

                def project(doc, side=side, aliases=aliases, versions=versions):
                    return [
                        [aliases[k], versions.setdefault((k, v), str(len(versions) + 1))]
                        for k, v in doc[side].items()
                    ]

                payload = {"before": project(old), "after": project(fresh)}
                changes = compare(payload, peer, timer)
                diffs[side] = {
                    k: [labels[int(i) - 1] for i in indices] for k, indices in changes.items()
                }
            changed = any(any(d.values()) for d in diffs.values())
            return {"status": "drift" if changed else "unchanged", **diffs}
        except (Fault, OSError):
            return {"status": "unknown"}

    def ready(self, token):
        status = self.check(token)["status"]
        if status != "unchanged":
            raise Fault(status, "The selected files or guidance are not at the recorded baseline.")
        return self.db.get(self.identity, token)["files"]

    def read(self, token, path):
        files = self.ready(token)
        if not isinstance(path, str) or path not in files:
            raise Fault("denied")
        data = self._read(path)
        if digest(data) != files[path]:
            raise Fault("drift")
        return _text(data)

    def propose(self, key, token, path, replacement):
        before = self.read(token, path)
        if (
            not isinstance(replacement, str)
            or not replacement
            or len(replacement.encode()) > MAX_FILE
        ):
            raise Fault("invalid_request")
        _text(replacement.encode())
        if (
            before == replacement
            or not replacement.endswith("\n")
            or (before and not before.endswith("\n"))
        ):
            raise Fault("invalid_request", "Use changed text ending in LF for both versions.")
        self.db.propose(key, token, path, replacement)

    def review(self, key):
        token, path, replacement = self.db.proposal(key)
        old = self.read(token, path)
        checksum = digest(dump([key, token, path, old, replacement]).encode())
        diff = "".join(
            difflib.unified_diff(
                old.splitlines(True),
                replacement.splitlines(True),
                fromfile="a/" + path,
                tofile="b/" + path,
            )
        )
        return {"approval": checksum, "diff": diff}

    @contextmanager
    def _apply_lock(self):
        # A single receipt can cover different target inodes in different directories.
        root = os.open(self.root, DIR)
        try:
            self._verify_root(root)
            try:
                fcntl.flock(root, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Fault("conflict", "Another apply is in progress in this workspace.") from None
            yield
        finally:
            os.close(root)

    def apply(self, key, approval):
        # Only an explicit operator command reaches here. Require a quiet project;
        # flock serializes cooperating writers, not arbitrary editor processes.
        with self._apply_lock():
            self._apply_locked(key, approval)

    def _apply_locked(self, key, approval):
        token, path, replacement = self.db.proposal(key)
        if self.review(key)["approval"] != approval:
            raise Fault("denied", "Approval must match the complete reviewed change.")
        with self._open(path) as (parent, name, original):
            fcntl.flock(original, fcntl.LOCK_EX | fcntl.LOCK_NB)
            st = _regular(original)
            if (
                st.st_uid != os.geteuid()
                or st.st_mode & 0o7111
                or not st.st_mode & 0o200
                or os.listxattr(original)
            ):
                raise Fault(
                    "unsafe_file",
                    "Apply requires an owned writable non-executable without extended attributes.",
                )
            tmp = ".vox-" + new_id()
            fd = os.open(
                tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600, dir_fd=parent
            )
            renamed = False
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(replacement.encode())
                    f.flush()
                    # chmod can unmask named readers inherited from a directory ACL.
                    _replacement_stat(fd, st)
                    os.fchmod(fd, st.st_mode & 0o666)
                    os.fsync(fd)
                    files = self.ready(token)
                    if (
                        not os.path.samestat(
                            st, os.stat(name, dir_fd=parent, follow_symlinks=False)
                        )
                        or digest(read_fd(original)) != files[path]
                        or not os.path.samestat(
                            _replacement_stat(fd, st),
                            os.stat(tmp, dir_fd=parent, follow_symlinks=False),
                        )
                    ):
                        raise Fault("drift")
                # Consume first: a crash must never enable automatic replay.
                self.db.consume(key)
                try:
                    os.replace(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
                except OSError:
                    raise Fault(
                        "operation_failed",
                        "Rename failed. Proposal consumed. Inspect the file before retrying.",
                    ) from None
                renamed = True
            finally:
                if not renamed:
                    with suppress(OSError):
                        os.unlink(tmp, dir_fd=parent)
            try:
                os.fsync(parent)
            except OSError:
                raise Fault(
                    "unknown",
                    "File replaced, but directory sync failed. Durability is uncertain. "
                    "Inspect the file before retrying.",
                ) from None
