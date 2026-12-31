"""Exercise MCP negotiation and byte limits through the stdio transport."""

import io
import json
import unittest
from unittest.mock import Mock, patch

from vox.contract import MAX_FRAME, dump
from vox.server import Server, serve

PING = b'{"jsonrpc":"2.0","id":7,"method":"ping"}\n'
PONG = {"jsonrpc": "2.0", "id": 7, "result": {}}


def exchange(data, service):
    with (
        io.TextIOWrapper(io.BytesIO(data), encoding="utf-8") as source,
        io.TextIOWrapper(io.BytesIO(), encoding="utf-8") as sink,
        patch("sys.stdin", source),
        patch("sys.stdout", sink),
    ):
        status = serve(service)
        return status, sink.buffer.getvalue()


class Stdio(unittest.TestCase):
    def test_request_limit_includes_lf(self):
        frame = PING[:-1].ljust(MAX_FRAME - 1) + b"\n"
        status, output = exchange(frame, Server())
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output), PONG)
        for invalid in (b" " + frame, PING[:-1]):
            with self.subTest(size=len(invalid)):
                status, output = exchange(invalid, Server())
                self.assertEqual(status, 2)
                self.assertEqual(json.loads(output)["error"]["code"], -32700)

    def test_response_limit_includes_lf(self):
        service = Mock()
        packet = {**PONG, "result": {"text": ""}}
        padding = MAX_FRAME - len(dump(packet).encode("utf-8")) - 1
        packet["result"]["text"] = "x" * padding
        service.handle.return_value = packet
        status, output = exchange(PING, service)
        self.assertEqual(status, 0)
        self.assertEqual(len(output), MAX_FRAME)
        self.assertTrue(output.endswith(b"\n"))
        self.assertEqual(json.loads(output), packet)

        packet["result"]["text"] += "x"
        status, output = exchange(PING, service)
        self.assertEqual(status, 0)
        self.assertLessEqual(len(output), MAX_FRAME)
        self.assertTrue(output.endswith(b"\n"))
        failure = json.loads(output)
        self.assertEqual(failure["id"], 7)
        self.assertEqual(failure["error"]["code"], -32603)
        self.assertNotIn("result", failure)

    def test_parse_error_does_not_consume_next_request(self):
        status, output = exchange(b"{\n" + PING, Server())
        self.assertEqual(status, 0)
        failure, pong = map(json.loads, output.splitlines())
        self.assertEqual(failure["error"]["code"], -32700)
        self.assertEqual(pong, PONG)

    def test_negotiation_and_tool_results(self):
        for requested, negotiated, structured in (
            ("2025-11-25", "2025-11-25", True),
            ("2025-06-18", "2025-06-18", True),
            ("2025-03-26", "2025-11-25", True),
            ("2024-11-05", "2024-11-05", False),
        ):
            with self.subTest(version=requested):
                requests = [
                    {
                        "id": 0,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": requested,
                            "capabilities": {},
                            "clientInfo": {"name": "test", "version": "1"},
                        },
                    },
                    {"method": "notifications/initialized"},
                    {"id": 1, "method": "tools/list"},
                    {
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "scope_delta",
                            "arguments": {"before": [], "after": [["α", "value"]]},
                        },
                    },
                ]
                data = "".join(dump({"jsonrpc": "2.0", **r}) + "\n" for r in requests)
                status, output = exchange(data.encode("utf-8"), Server(allowed=True))
                self.assertEqual(status, 0)
                self.assertTrue(output.endswith(b"\n"))
                init, listing, call = map(json.loads, output.splitlines())
                self.assertEqual([init["id"], listing["id"], call["id"]], [0, 1, 2])
                self.assertEqual(init["result"]["protocolVersion"], negotiated)
                self.assertEqual([t["name"] for t in listing["result"]["tools"]], ["scope_delta"])
                result = call["result"]
                expected = {"added": ["α"], "changed": [], "removed": []}
                self.assertFalse(result["isError"])
                self.assertEqual(json.loads(result["content"][0]["text"]), expected)
                if structured:
                    self.assertEqual(result["structuredContent"], expected)
                else:
                    self.assertNotIn("structuredContent", result)
