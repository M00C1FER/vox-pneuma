"""Order-preserving reference and optional, isolated second opinion."""

import os
import stat
import tempfile
from pathlib import Path

from .contract import REQUIRED, Binding, Deadline, Fault, Grant, Request, call, digest, parse
from .process import run_child

DELTA = "scope.delta/v1"
FEATURES = REQUIRED | {"ordered"}
BWRAP = "/usr/bin/bwrap"


def _side(items):
    if not isinstance(items, list) or len(items) > 256:
        raise Fault("invalid_request")
    values = {}
    for pair in items:
        if not isinstance(pair, list) or len(pair) != 2:
            raise Fault("invalid_request")
        for part in pair:
            try:
                if not isinstance(part, str) or not 1 <= len(part.encode("utf-8")) <= 256:
                    raise Fault("invalid_request")
            except UnicodeError:
                raise Fault("invalid_request") from None
        if pair[0] in values:
            raise Fault("invalid_request")
        values[pair[0]] = pair[1]
    return values


def reference(data):
    if not isinstance(data, dict) or set(data) != {"before", "after"}:
        raise Fault("invalid_request")
    a, b = _side(data["before"]), _side(data["after"])
    return {
        "added": [k for k in b if k not in a],
        "changed": [k for k, v in b.items() if k in a and a[k] != v],
        "removed": [k for k in a if k not in b],
    }


def compare(data, peer=None, timer=None):
    timer = timer or Deadline.after(5000)
    timer.left()
    expected = reference(data)
    if peer is not None:
        if "ordered" not in peer.features:
            raise Fault("incompatible")
        actual = call(Request(DELTA), data, timer, Grant(frozenset({DELTA})), peer)
        if expected != actual:
            raise Fault("unknown")
    timer.left()
    return expected


def _image(path, sha):
    if not path.is_absolute() or not os.access(BWRAP, os.X_OK):
        raise Fault("unavailable", "An absolute worker and usable bubblewrap are required.")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or not st.st_mode & 0o111:
                raise Fault("unavailable")
            image = f.read(16 * 1024 * 1024 + 1)
    except OSError:
        raise Fault("unavailable") from None
    if len(image) > 16 * 1024 * 1024 or not image.startswith(b"\x7fELF") or digest(image) != sha:
        raise Fault("incompatible", "Use the reviewed executable and its exact SHA-256.")
    return image


def _isolated(image, args, payload, timer):
    # Run only the verified bytes, not a path that can change after verification.
    with tempfile.TemporaryDirectory(prefix="vox-worker-") as tmp:
        exe = Path(tmp) / "delta"
        exe.write_bytes(image)
        exe.chmod(0o500)
        cmd = [BWRAP, "--unshare-all", "--die-with-parent", "--cap-drop", "ALL", "--clearenv"]
        for lib in ("/lib", "/lib64"):
            if os.path.isdir(lib):
                cmd.extend(["--ro-bind", lib, lib])
        cmd.extend(["--ro-bind", str(exe), "/delta", "--chdir", "/", "--", "/delta", *args])
        return run_child(cmd, payload, timer, limit=32768)


def _project(frame):
    # Only ordinal aliases cross the trust boundary. No path, digest or file text.
    keys, values = {}, {}
    rows = [f"{frame['method']} {frame['id']} {frame['attempt']} {frame['remaining_ms']}"]
    for side in ("before", "after"):
        line = []
        for key, value in frame["input"][side]:
            label = keys.setdefault(key, len(keys) + 1)
            version = values.setdefault((key, value), len(values) + 1)
            line.append(f"{label}:{version}")
        rows.append(" ".join(line))
    return ("\n".join(rows) + "\n").encode("ascii"), {str(n): k for k, n in keys.items()}


def native(path, sha, timer):
    image = _image(Path(path), sha)
    try:
        metadata = parse(_isolated(image, ["--describe"], b"", timer), "incompatible")
    except Fault as fault:
        if fault.code == "operation_failed":
            raise Fault(
                "unavailable", "The isolated worker probe failed. Check user namespaces."
            ) from None
        raise
    if metadata != {"method": DELTA, "features": sorted(FEATURES)}:
        raise Fault("incompatible")

    def send(frame, clock):
        from .contract import dump

        payload, aliases = _project(frame)
        response = parse(_isolated(image, [], payload, clock), "invalid_reply")
        if not isinstance(response, dict):
            raise Fault("invalid_reply")
        if "result" in response:
            result = response["result"]
            if not isinstance(result, dict) or set(result) != {"added", "changed", "removed"}:
                raise Fault("invalid_reply")
            for field, ids in result.items():
                if (
                    not isinstance(ids, list)
                    or len(ids) > 256
                    or not all(isinstance(i, str) and i in aliases for i in ids)
                ):
                    raise Fault("invalid_reply")
                result[field] = [aliases[i] for i in ids]
        return dump(response)

    return Binding(DELTA, FEATURES, send)
