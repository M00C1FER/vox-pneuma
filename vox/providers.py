"""One turn format for trusted CLI programs and loopback HTTP models."""

from __future__ import annotations

import http.client
import os
import signal
from contextlib import contextmanager
from dataclasses import dataclass

from .clients import CLIENTS
from .contract import MAX_FRAME, REQUIRED, Binding, Fault, Grant, Request, call, dump, parse
from .process import run_child

CHAT = "model.turn/v1"


@dataclass(frozen=True)
class Turn:
    action: dict
    assistant: dict
    usage: tuple = (None, None)
    tool_id: str = ""


def _check_action(data):
    if isinstance(data, dict):
        if set(data) == {"answer"} and isinstance(data["answer"], str) and data["answer"].strip():
            return data
        if (
            set(data) == {"tool", "arguments"}
            and isinstance(data["tool"], str)
            and isinstance(data["arguments"], dict)
        ):
            return data
    raise Fault("invalid_reply")


def _dialogue(messages, tools):
    if tools is not None:
        return dump({"messages": messages, "tools": tools})
    if len(messages) == 1:
        return messages[0]["content"]
    return "\n".join(m["role"] + ": " + m["content"] for m in messages) + "\nassistant:"


def _invoke(profile, payload, timer):
    argv = list(profile.argv)
    if profile.backend == "cli" and "{prompt}" in argv:
        if len(payload) > 120000 or b"\x00" in payload:
            raise Fault("limit", "Use standard input for large prompts.")
        argv[argv.index("{prompt}")] = payload.decode("utf-8")
        payload = b""
    extra = {name: os.environ[name] for name in profile.pass_env}
    client = CLIENTS.get(profile.backend)
    if client:
        extra.update(client.defaults)
    try:
        return run_child(argv, payload, timer, extra=extra)
    except Fault as fault:
        if client and fault.code == "operation_failed":
            raise Fault(
                fault.code,
                "Check the CLI version, authentication grant and model. Vox did not retry.",
            ) from None
        raise


def _cli(profile, messages, tools, timer):
    if profile.mode == "framed":

        def send(frame, clock):
            return _invoke(profile, (dump(frame) + "\n").encode(), clock)

        packet = {"messages": messages, "tools": tools}
        data = call(
            Request(CHAT), packet, timer, Grant(frozenset({CHAT})), Binding(CHAT, REQUIRED, send)
        )
        action = _check_action(data)
        return Turn(action, {"role": "assistant", "content": dump(action)})
    raw = _invoke(
        profile,
        _dialogue(messages, tools if profile.mode == "tools" else None).encode("utf-8"),
        timer,
    )
    try:
        text = raw.decode("utf-8", "strict")
    except UnicodeError:
        raise Fault("invalid_reply") from None
    return _plain(text, profile.mode)


def _plain(text, mode, usage=(None, None)):
    if not isinstance(text, str):
        raise Fault("invalid_reply")
    action = parse(text, "invalid_reply") if mode == "tools" else {"answer": text}
    return Turn(_check_action(action), {"role": "assistant", "content": text}, usage)


@contextmanager
def _alarm(timer):
    # CLI owns the main thread. Socket inactivity timeouts alone allow slow-drip replies.
    def expired(signum, frame):
        raise Fault("expired")

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, timer.left() / 1000)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _post(profile, body, timer):
    path = "/api/chat" if profile.backend == "ollama" else "/v1/chat/completions"
    payload = dump(body).encode()
    if len(payload) > MAX_FRAME:
        raise Fault("limit", "Request too large. Clear the chat or use a smaller scope.")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Connection": "close",
    }
    if profile.key_env:
        value = os.environ[profile.key_env]
        if not value or not value.isascii() or not value.isprintable():
            raise Fault("invalid_config")
        headers["Authorization"] = "Bearer " + value
    con = http.client.HTTPConnection(profile.host, profile.port, timeout=timer.left() / 1000)
    try:
        with _alarm(timer):
            con.request("POST", path, body=payload, headers=headers)
            with con.getresponse() as response:
                if response.status != 200:
                    raise Fault(
                        "operation_failed",
                        f"Local endpoint returned HTTP {response.status}. Check model and path.",
                    )
                raw = response.read(MAX_FRAME + 1)
                if len(raw) > MAX_FRAME:
                    raise Fault("limit")
                if response.length not in (None, 0):
                    raise Fault("invalid_reply")
    except TimeoutError:
        raise Fault("expired") from None
    except (http.client.HTTPException, OSError, ValueError):
        raise Fault("unavailable", "Check the loopback server, model name and port.") from None
    finally:
        con.close()
    timer.left()
    return parse(raw, "invalid_reply")


def _usage(source, names):
    if not isinstance(source, dict):
        return (None, None)

    def count(n):
        return n if type(n) is int and 0 <= n <= 10**9 else None

    return tuple(count(source.get(key)) for key in names)


def _http(profile, messages, tools, timer):
    body = {"model": profile.model, "messages": messages, "stream": False}
    if profile.mode == "native" and tools:
        body["tools"] = tools
    result = _post(profile, body, timer)
    if not isinstance(result, dict) or result.get("error"):
        raise Fault("invalid_reply")
    ollama = profile.backend == "ollama"
    if ollama:
        msg = result.get("message")
        if result.get("done") is not True or result.get("done_reason") not in (None, "stop"):
            raise Fault("invalid_reply", "The model did not complete its reply.")
        usage = _usage(result, ("prompt_eval_count", "eval_count"))
    else:
        choices = result.get("choices")
        if (
            not isinstance(choices, list)
            or len(choices) != 1
            or not isinstance(choices[0], dict)
            or choices[0].get("finish_reason") not in ("stop", "tool_calls")
        ):
            raise Fault("invalid_reply", "Expected one complete chat completion.")
        msg = choices[0].get("message")
        usage = _usage(result.get("usage"), ("prompt_tokens", "completion_tokens"))
    if (
        not isinstance(msg, dict)
        or msg.get("role", "assistant") != "assistant"
        or msg.get("refusal")
    ):
        raise Fault("invalid_reply")
    calls = msg.get("tool_calls")
    if not ollama and bool(calls) != (choices[0]["finish_reason"] == "tool_calls"):
        raise Fault("invalid_reply")
    if calls is None or calls == []:
        return _plain(msg.get("content"), profile.mode, usage)
    if profile.mode != "native" or not isinstance(calls, list) or len(calls) != 1:
        raise Fault("invalid_reply", "Only one declared tool call per turn is supported.")
    entry = calls[0]
    if (
        not isinstance(entry, dict)
        or entry.get("type", "function") != "function"
        or not isinstance(entry.get("function"), dict)
    ):
        raise Fault("invalid_reply")
    fn = entry["function"]
    key = entry.get("id", "")
    if not isinstance(key, str) or len(key) > 128 or (not ollama and not key):
        raise Fault("invalid_reply")
    args = fn.get("arguments")
    if not ollama:
        if not isinstance(args, str):
            raise Fault("invalid_reply")
        args = parse(args, "invalid_reply")
    action = _check_action({"tool": fn.get("name"), "arguments": args})
    record = {"function": {"name": action["tool"], "arguments": args if ollama else dump(args)}}
    if not ollama:
        record.update({"type": "function", "id": key})
    return Turn(action, {"role": "assistant", "tool_calls": [record], "content": ""}, usage, key)


def send(profile, messages, tools, timer):
    if profile.backend == "cli" or profile.backend in CLIENTS:
        return _cli(profile, messages, tools, timer)
    return _http(profile, messages, tools, timer)
