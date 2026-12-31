# Linux acceptance gates

This document describes checks, not a certificate. [The manual workflow](https://github.com/M00C1FER/vox-pneuma/actions/workflows/linux.yml) runs the release gate on Ubuntu with CPython 3.11, 3.13 and 3.14. Verify the run's commit, completion status and job details. Reproduce locally with [CONTRIBUTING.md](../CONTRIBUTING.md).

`tests/gate.py` inventories the exact test names and requires one pass for every ID, with no skipped or expected failures. The rows below are intentionally tied to behaviors, not vendor implementations.

| ID | What must hold |
|---|---|
| A01 | A compiler or runtime on PATH cannot substitute for a missing approved worker. |
| A02 | Wrong operation version or missing capability stops dispatch. |
| A03 | Claimed identity or urgency cannot grant a method. |
| A04 | Non-local or delegated authority cannot invoke the local operation. |
| A05 | Four elapsed seconds reduce a thirty-second budget to at most 26,000 ms; a later hop deducts additional time. |
| A06 | Equality is expired. Late replies never become results. |
| A07 | A peer without deadline semantics is incompatible. |
| A08 | Missing, future, negative and wrongly typed issue times fail. |
| A09 | Unknown scheduling tiers cannot escalate a request. |
| A10 | A successful exit with raw text cannot satisfy a typed binding. |
| A11 | Unnegotiated reply fields are refused. |
| A12 | Request ID, method and attempt must match with correct types. |
| A13 | A zero-exit typed operation error remains a failure. |
| A14 | Added, changed and removed label identities agree. |
| A15 | Current order for additions and changes; prior order for removals. |
| A16 | Duplicate labels/keys, invalid encoding, non-finite and oversized data fail. |
| A17 | Valid supplementary, replacement, composed and decomposed characters remain distinct. |
| A18 | Guidance-only drift is detected without moving the baseline. |
| A19 | Wrong workspace, missing, retired and unsafe receipts fail before comparison. |
| A20 | A same-count disagreement is unknown, not a successful check. |
| A21 | Matching checks are not approvals or independent evidence. |
| A22 | Kill, timeout and partial output yield unknown with no replay. |
| A23 | Neither an in-flight request nor a claimed reply earns file-match credit. |
| A24 | Premature, mismatched or wrong-attempt proof cannot promote a run. |
| A25 | Repeat deliveries earn no extra credit or execution; conflicting bodies are rejected. |
| A26 | Reference → sandboxed native → reference agrees while a read-only observer is stopped. |
| A27 | The server independently refuses a tool outside its launch grant. |
| A28 | The server rejects wrong types before calling the worker. |
| A29 | A rolling quota rejects excess work, then recovers. |
| A30 | Disallowed worker data cannot appear in a client result or error log. |
| A31 | After a real CLI child starts, SIGTERM and SIGHUP each stop the process group and record cancellation. |
| A32 | Without required isolation the worker is unavailable; the baseline is not replaced. |

## Interpreting the other tests

`tests/test_terminal.py` starts the real command, drives stdin and temporary state, exercises actual child processes and uses local HTTP fixtures for both chat formats. Its deterministic providers do **not** demonstrate model quality or prove compatibility with a particular vendor. `tests/test_boundaries.py` adds generated comparison cases, malformed input, permission checks, I/O and concurrency tests. No live API key or model download is needed to run these tests.

`tests/test_clients.py` creates disposable executables that record argv, stdin and the **names** of environment variables. It checks Claude Code, Codex, GitHub Copilot CLI and Grok presets, including missing/ambiguous config, a two-turn scoped read, a nonzero exit, chat reset, discovery and refusal to pass an unrelated account. It neither installs vendor binaries nor contacts a service.

`tests/test_recovery.py` covers atomic schema creation, live and abandoned ledger locks, finalization under contention and proposal cleanup. `tests/test_stdio.py` checks protocol selection, the encoded line limit including LF, ordinary requests and parse-error recovery. These are additional regressions, not extra numbered gates.

The last CI step runs `tests/installed.py` against the installed wheel, not the source import. It checks discovery and a Copilot-shaped stdin recorder, then uses [the offline tutorial](workflow.md) with a fixed, non-model adapter in a disposable project. It requires the expected diff before applying it, verifies the resulting bytes and checks that the approval cannot be reused. It never runs generated code.

A separate offline test kept the same receipt and switched the framed tutorial adapter from Python to Node.js, then jq, then back to Python. All four runs produced the same diff and answer, with distinct approvals and an unchanged file. Retiring the receipt removed the pending proposals. These were small deterministic adapters, not models or runtime dependencies. [Try a second implementation](contracts.md#try-a-second-implementation) with `jq`.

A passing gate applies only to these cases on the named revision. It is not evidence that every CLI can run unattended, every model can use tools, an external server stopped computing, or an arbitrary program is safe. A provider's configuration check, an actual inference request, a native tool round trip and verified workspace output are different levels of evidence.

## Local compatibility checks

These are **separate from CI**. In a Linux test environment with only loopback networking, the standalone programs below ran with temporary homes and local inference. No cloud accounts, real secrets, personal config or private code were used. The text check asked for the capital of France and required just the city name, ignoring case and final punctuation. It is a transport check, not a reasoning benchmark.

| Client | Local path that returned the answer | Scope of the result |
|---|---|---|
| GitHub Copilot CLI 1.0.129 | `--agent copilot --url` with llama.cpp and with Ollama | Offline mode, no login; an explicit empty tool list matters. |
| Claude Code 2.1.358 | `--agent claude`, local Messages endpoint via `ANTHROPIC_BASE_URL` | Bare mode with a non-secret placeholder required by the client. |
| Codex CLI 0.180.0 | `--agent codex --local-provider ollama` | Exact locally installed model tag; not a cloud or LM Studio test. |
| Grok Build 1.0.122 | `--agent grok`, local endpoint via `GROK_XAI_API_BASE_URL` and `GROK_MODELS_BASE_URL` | Placeholder key. The main answer worked even when a separate title request failed. |
| Ollama 0.40.26 | `--backend ollama`, `--backend openai` and generic `--backend cli` | Native chat endpoint, compatible chat endpoint and `ollama run` over stdin. |

These trials used Qwen2.5-0.5B-Instruct Q4_K_M, not the vendors’ hosted models. They do **not** verify subscription sign-in, remote inference, vendor-side tool restrictions or the ability of a named CLI to perform Vox edits. Client flags change; check the [setup guide](backends.md) and test your version before granting access. A program can also print banners or terminators: `llama-cli` and `llama-completion` returned the city with extra output. Prefer a chat server when you need a clean answer.

### What the client checks found

One mixed-client run through Codex returned a wrong city despite a successful exit. In three subsequent trials, one after four other Ollama requests, a loopback check confirmed the expected prompt reached Ollama, the answer matched the server’s response, and the result was correct. The original error was not reproduced or explained. A `claimed` run is not a correctness score.

A two-turn check asked each client to acknowledge a word, then repeat it. With Qwen2.5-0.5B, all four clients delivered both turns to the server, but only Claude Code returned both expected answers. With Qwen3-1.7B, Claude Code again returned both answers. Copilot and Grok repeated the acknowledgment instead of the word; Codex with Ollama configured for 96 output tokens returned no usable first answer (`invalid_reply`).

A separate Codex check used an 8,192-token context and raised the output limit to 512. The first turn succeeded. The second request contained both turns, but the server reported 512 generated tokens with no visible answer. Vox rejected the empty result. HTTP success and token counts alone do not establish a usable reply.

Clients add their own instructions and can advertise internal functions even with restrictive flags. For local chat, try a direct HTTP profile before adding a client layer.

### Coding through a named CLI

We sent the [two-line Python exercise](workflow.md#if-you-use-a-coding-cli) through each CLI over stdin. A plain suggestion and a proposal are **different tests**. We inspected the returned text and parsed the Python without executing it. For the proposal we required a scoped read, a full replacement preserving the final newline and the expected diff. We compared the code inside any Markdown fence separately from exact formatting. We did not repair malformed code or tool replies.

| CLI | Qwen2.5-0.5B text suggestion | Qwen3-1.7B text suggestion |
|---|---|---|
| GitHub Copilot CLI | Correct multiplication, one extra space of indentation | Kept the bug and lost indentation |
| Claude Code | Correct code inside a Markdown fence | Exact two-line fix |
| Codex CLI | Repeated the original bug | Not tested on this exercise |
| Grok Build | Equivalent `2 * n` | Client failed |

None of those client/model pairs completed the same exercise in `--mode tools`. In the Qwen3 trials, Claude Code requested a read and then a replacement; Copilot requested a replacement without the read. Neither replacement passed validation. Other trials returned invalid replies or client errors. **Every original file remained unchanged.** Use a tested native model or the offline adapter for a first review-and-apply exercise. These are individual observations with small local models, not rankings of the clients or their hosted services.

In a separate Qwen3-1.7B trial, we asked for JSON with every newline encoded as `\n`, including the last one. Both GitHub Copilot CLI and Claude Code requested `read_file`, and both sent the original file to the local model on the next turn. Vox rejected Copilot’s reply (`invalid_reply`) and Claude’s replacement (`invalid_request`: changed text ending in LF required). Neither file changed.

### Local model results

Direct chat-completions tests used CPU inference with llama.cpp b13869, a model alias of `local`, the model’s chat template, temperature zero and reasoning output off. The chat check asked for a word supplied in a previous turn. The read check required a real `read_file` call and the city `Riga` alone. The edit check required `read_file`, then `propose_file`, then an exact reviewed diff. It also required the original to remain unchanged. No model-generated code was executed.

| Model | Short reply and two-turn recall | Native read | Native edit |
|---|---|---|---|
| Qwen3-1.7B Q8_0 | Passed | Passed | Exact proposal |
| Qwen2.5-0.5B-Instruct Q4_K_M | Passed | Called the tool but added prose | Read only; no exact proposal |
| SmolLM2-1.7B-Instruct Q4_K_M | Passed | Did not call the tool | No proposal |

A separate Qwen3 run compared the proposal against an independently specified, known two-line fixture. Vox refused a wrong approval, accepted the exact approved bytes once, reported drift and refused reuse. The test restored the original bytes. An approval confirms **which bytes**, not whether arbitrary code is safe.

None of those three models completed the same edit with text-emulated `--mode tools`. Vox rejected the invalid replies. A different prompt, template, quantization, context length or runtime can change these results.

To try the native edit against your own local server, start in a new, disposable directory. Substitute the actual model ID and port. Review the result; do not apply it to test the transport.

```sh
printf 'def twice(n):\n    return n + 2\n' > calc.py
scope=$(vox mark calc.py) && \
  vox run --events --backend openai --url http://127.0.0.1:18080 --model local \
    --timeout 600 --mode native --scope "$scope" --propose \
    'Use read_file on calc.py first. Then call propose_file with the full contents of calc.py, replacing only the + operator by *. Keep the same indentation and trailing newline. When the tool confirms the proposal, reply only STAGED.'
```

Use `vox review RUN_ID` with the reported run ID if a proposal exists. Check that only `+` changed to `*` in the diff and `calc.py` is still unchanged. Use `vox retire "$scope"` to discard the receipt and any pending proposal. The word `STAGED` alone proves nothing.
