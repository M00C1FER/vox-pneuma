"""Public operation contract. Authority is never taken from a frame."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_FRAME = 1_048_576
REQUIRED = frozenset({"deadline", "correlation", "strict-result"})


class Fault(Exception):
    """Only local, fixed diagnostics may be displayed or recorded."""

    def __init__(self, code: str, hint: str = ""):
        self.code, self.hint = code, hint
        super().__init__(code)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def new_id() -> str:
    return uuid.uuid4().hex


def valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{32}", value))


def dump(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def _pairs(entries):
    result = {}
    for key, value in entries:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _scalar_tree(obj, depth=0):
    if depth > 32:
        raise ValueError
    if isinstance(obj, str):
        obj.encode("utf-8", "strict")
    elif isinstance(obj, float) and not math.isfinite(obj):
        raise ValueError
    elif isinstance(obj, list):
        for item in obj:
            _scalar_tree(item, depth + 1)
    elif isinstance(obj, dict):
        for key, value in obj.items():
            _scalar_tree(key, depth + 1)
            _scalar_tree(value, depth + 1)


def parse(raw: bytes | str, code: str = "invalid_request", limit: int = MAX_FRAME):
    try:
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "strict")
        if not isinstance(raw, bytes) or len(raw) > limit:
            raise ValueError
        obj = json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=_pairs)
        _scalar_tree(obj)
        return obj
    except (ValueError, RecursionError, OverflowError):
        raise Fault(code) from None


@dataclass(frozen=True)
class Deadline:
    end_ns: int
    clock: Callable[[], int] = time.monotonic_ns

    @classmethod
    def after(cls, ms, clock=time.monotonic_ns):
        if type(ms) is not int or not 1 <= ms <= 3_600_000:
            raise Fault("invalid_request")
        return cls(clock() + ms * 1_000_000, clock)

    @classmethod
    def from_stamp(cls, seconds, issued_ms, *, now_ms=None, clock=time.monotonic_ns):
        start = clock()
        if now_ms is None:
            now_ms = time.time_ns() // 1_000_000
        if (
            type(seconds) is not int
            or not 1 <= seconds <= 3600
            or type(issued_ms) is not int
            or type(now_ms) is not int
            or not 0 <= issued_ms <= now_ms
        ):
            raise Fault("invalid_request")
        left = 1000 * seconds - (now_ms - issued_ms)
        if left <= 0:
            raise Fault("expired")
        return cls(start + left * 1_000_000, clock)

    def left(self):
        ms = (self.end_ns - self.clock()) // 1_000_000
        if ms <= 0:
            raise Fault("expired")
        return ms

    def shorten(self, ms):
        return Deadline(min(self.end_ns, self.clock() + ms * 1_000_000), self.clock)


@dataclass(frozen=True)
class Grant:
    methods: frozenset[str]
    channel: str = "local"

    def require(self, method):
        if self.channel != "local" or method not in self.methods:
            raise Fault("denied")


@dataclass(frozen=True)
class Request:
    method: str
    id: str = field(default_factory=new_id)
    attempt: int = 1

    def __post_init__(self):
        if not valid_id(self.id) or type(self.attempt) is not int or not 1 <= self.attempt <= 100:
            raise Fault("invalid_request")

    def identity(self):
        return {"id": self.id, "method": self.method, "attempt": self.attempt}


@dataclass(frozen=True)
class Binding:
    method: str
    features: frozenset[str]
    send: Callable[[dict, Deadline], bytes | str]


def call(
    request: Request,
    data: dict,
    timer: Deadline,
    grant: Grant,
    peer: Binding | None,
    *,
    tier="interactive",
) -> dict:
    grant.require(request.method)
    if peer is None:
        raise Fault("unavailable")
    if (
        peer.method != request.method
        or not REQUIRED.issubset(peer.features)
        or tier != "interactive"
    ):
        raise Fault("incompatible")
    identity = request.identity()
    frame = {**identity, "input": data, "remaining_ms": timer.left()}
    if len(dump(frame)) > MAX_FRAME:
        raise Fault("limit")
    frame["remaining_ms"] = timer.left()
    raw = peer.send(frame, timer)
    timer.left()
    reply = parse(raw, "invalid_reply")
    if (
        not isinstance(reply, dict)
        or type(reply.get("attempt")) is not int
        or any(reply.get(k) != v for k, v in identity.items())
    ):
        raise Fault("invalid_reply")
    if set(reply) == identity.keys() | {"error"} and reply["error"] == "operation_failed":
        raise Fault("operation_failed")
    if set(reply) != identity.keys() | {"result"} or not isinstance(reply["result"], dict):
        raise Fault("invalid_reply")
    return reply["result"]
