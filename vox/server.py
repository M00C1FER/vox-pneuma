"""A small synchronous, local-only MCP stdio server. No network or workspace access."""

from __future__ import annotations

import sys
import time
from collections import deque

from .contract import MAX_FRAME, Deadline, Fault, dump, parse
from .delta import compare

STRUCTURED_PROTOCOLS = ("2025-11-25", "2025-06-18")
PROTOCOLS = (*STRUCTURED_PROTOCOLS, "2024-11-05")
PAIR = {
    "type": "array",
    "minItems": 2,
    "maxItems": 2,
    "items": {"type": "string", "minLength": 1, "maxLength": 256},
}
TOOL = {
    "name": "scope_delta",
    "description": "Compare two ordered lists of opaque [label,value] pairs. Use unique labels and UTF-8 fields of at most 256 bytes.",
    "inputSchema": {
        "type": "object",
        "properties": {
            name: {"type": "array", "maxItems": 256, "items": PAIR} for name in ("before", "after")
        },
        "required": ["before", "after"],
        "additionalProperties": False,
    },
}


def error(key, code, message):
    return {"jsonrpc": "2.0", "id": key, "error": {"code": code, "message": message}}


class Server:
    def __init__(self, allowed=False, peer=None, *, quota=4, clock=time.monotonic):
        self.allowed = allowed is True
        self.peer = peer
        self.quota = quota
        self.clock = clock
        self.starts = deque()
        self.stage = "new"
        self.version = None

    def invoke(self, arguments):
        if not self.allowed:
            raise Fault("denied")
        now = self.clock()
        while self.starts and self.starts[0] <= now - 1:
            self.starts.popleft()
        if len(self.starts) >= self.quota:
            raise Fault("rate_limited")
        self.starts.append(now)
        return compare(arguments, self.peer, Deadline.after(3000))

    def handle(self, packet):
        if (
            not isinstance(packet, dict)
            or packet.get("jsonrpc") != "2.0"
            or not isinstance(packet.get("method"), str)
            or set(packet) - {"id", "jsonrpc", "method", "params"}
        ):
            return error(None, -32600, "Invalid request")
        key = packet.get("id")
        method, params = packet["method"], packet.get("params", {})
        if "id" not in packet:
            if (
                method == "notifications/initialized"
                and self.stage == "starting"
                and isinstance(params, dict)
            ):
                self.stage = "ready"
            return None
        if type(key) not in (int, str) or (isinstance(key, str) and len(key) > 200):
            return error(None, -32600, "Invalid request")
        if not isinstance(params, dict):
            return error(key, -32602, "Invalid params")

        def ok(data):
            return {"jsonrpc": "2.0", "id": key, "result": data}

        if method == "ping":
            return ok({})
        if method == "initialize" and self.stage == "new":
            version = params.get("protocolVersion")
            client = params.get("clientInfo")
            if (
                not isinstance(version, str)
                or not isinstance(params.get("capabilities"), dict)
                or not isinstance(client, dict)
                or not all(isinstance(client.get(k), str) for k in ("name", "version"))
            ):
                return error(key, -32602, "Invalid params")
            self.version = version if version in PROTOCOLS else PROTOCOLS[0]
            self.stage = "starting"
            from . import __version__

            return ok(
                {
                    "protocolVersion": self.version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "vox-pneuma", "version": __version__},
                }
            )
        if self.stage != "ready":
            return error(key, -32600, "Not initialized")
        if method == "tools/list":
            return ok({"tools": [TOOL] if self.allowed else []})
        if method != "tools/call":
            return error(key, -32601, "Method not found")
        if params.get("name") != "scope_delta" or set(params) - {"name", "arguments", "_meta"}:
            return error(key, -32602, "Invalid params")
        try:
            result = self.invoke(params.get("arguments"))
        except Fault as fault:
            public = {"denied", "invalid_request", "rate_limited", "expired"}
            code = fault.code if fault.code in public else "unavailable"
            return ok({"isError": True, "content": [{"type": "text", "text": code}]})
        except OSError:
            return ok({"isError": True, "content": [{"type": "text", "text": "unavailable"}]})
        body = {"isError": False, "content": [{"type": "text", "text": dump(result)}]}
        if self.version in STRUCTURED_PROTOCOLS:
            body["structuredContent"] = result
        return ok(body)


def _write_frame(response):
    frame = (dump(response) + "\n").encode("utf-8")
    if len(frame) > MAX_FRAME:
        failure = error(response.get("id"), -32603, "Response limit")
        frame = (dump(failure) + "\n").encode("utf-8")
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()


def serve(service):
    while True:
        line = sys.stdin.buffer.readline(MAX_FRAME + 1)
        if not line:
            return 0
        if len(line) > MAX_FRAME or not line.endswith(b"\n"):
            _write_frame(error(None, -32700, "Invalid frame"))
            return 2
        try:
            response = service.handle(parse(line))
        except Fault:
            response = error(None, -32700, "Parse error")
        if response is not None:
            _write_frame(response)
