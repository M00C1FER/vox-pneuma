# Open module contracts · v1

The operator owns the format and the tests, not an individual runtime. **Vox** is the meaning of a request. **Pneuma** is the set of constraints on delivery and execution. This is a software design, not a certification or a claim of interchangeability without tests.

```text
operator (run / chat / pipe)
  └─ host: state, budget, explicit capabilities, cancellation
       ├─ profile → CLI, loopback chat or Ollama → answer or tool request
       ├─ scoped read / stage → next turn with tool observation
       └─ claim → optional operator byte check

mark / check → Python reference ← agreement required → isolated native peer
status / history / report ← read-only local state
MCP stdio → separate launch grant and quota → comparison only
```

No shared database for plug-ins. No language-specific SDK or dynamic library is required. Receipts and run state stay in the host. An observer may exit without taking down execution. The CLI adapter and the optional comparison worker have **different trust levels**.

## Typed call

One UTF-8 JSON object per request; one reply, not a stream. An implementation must not reinterpret unexpected fields or ignore a mismatch. For an external `cli` adapter in `framed` mode, receive this shape on stdin (one request per process; illustrative messages shortened):

```json
{"method":"model.turn/v1","id":"00112233445566778899aabbccddeeff","attempt":1,"remaining_ms":26000,"input":{"messages":[{"role":"user","content":"Hello"}],"tools":[]}}
```

Echo the **call** identity, not the operator's run ID. Each turn has an independent ID. Return exactly one `result` or the fixed error:

```json
{"method":"model.turn/v1","id":"00112233445566778899aabbccddeeff","attempt":1,"result":{"answer":"Hello."}}
```

```json
{"method":"model.turn/v1","id":"00112233445566778899aabbccddeeff","attempt":1,"error":"operation_failed"}
```

`result` is either an answer or a tool/arguments object as defined in [backends](backends.md). The transport exit status must be zero for a well-formed reply; that is necessary but not sufficient for success. A command must never print debug logs to stdout. A named adapter that wants to use a raw text CLI must parse and wrap its output deliberately, not opportunistically accept a malformed typed reply.

### Try a second implementation

With the standalone `jq` executable at `/usr/bin/jq`, this is a complete UTF-8 echo adapter. It copies the call identity, checks the operation and remaining time, and returns the last message as an answer. No model, network, file scope or SDK is involved.

```sh
rule='if .method == "model.turn/v1" and .remaining_ms > 0 then {method, id, attempt, result: {answer: .input.messages[-1].content}} else error("unsupported") end'
argv=$(/usr/bin/jq -cn --arg rule "$rule" '["/usr/bin/jq","-c",$rule]') && \
  vox run --backend cli --mode framed --argv "$argv" 'Hello, Δ'
```

Expect `Hello, Δ`. To check rejection, change only the reply’s `attempt` field:

```sh
wrong=$(/usr/bin/jq -cn --arg rule "$rule | .attempt += 1" '["/usr/bin/jq","-c",$rule]') && \
  vox run --backend cli --mode framed --argv "$wrong" 'Hello, Δ'
```

The adapter exits successfully, but Vox must return `invalid_reply` (exit 2). For a multi-turn implementation, see the [Python example](../examples/edit_fixture.py) and [edit walkthrough](workflow.md). Treat all executable arguments as configuration, never interpolate a prompt into a program.

### Authority, deadlines and replay

- Caller authority is local context, not user-supplied `priority`, role, owner, or channel in a request body. Binding requires the exact method major and required `deadline`, `correlation` and `strict-result` features. Only the interactive tier is defined. The operator selects a mode; the model cannot switch transport, mode or tool permissions.
- A fresh CLI run establishes a trusted issue time. Only trusted ingress may supply a prior timestamp to `Deadline.from_stamp`. The host converts seconds to milliseconds once, subtracts elapsed time, rejects missing/future times and expires at equality. A 30 s request aged 4 s has at most 26,000 ms left. Monotonic time applies locally. Never serialize one machine's monotonic timestamp to another. The host remains authoritative if a child ignores its budget.
- JSON rejects duplicate members, broken UTF-8, isolated surrogates, non-finite numbers and excessive nesting. No Unicode normalization. The 1 MiB transport ceiling is not a context-size guarantee. A replacement must preserve identity, errors, privacy, ordering, deadlines and cancellation; otherwise use a new method major.
- Run IDs are 32 lowercase hex characters. Each request gets one attempt. Reuse of an ID with the same request fingerprint is a duplicate; a different fingerprint is a conflict. Both stop before the provider. There is no implicit retry. A child may already have done work when a response is lost. New IDs are new work, not exactly-once delivery across systems.

## Comparison

```sh
printf '%s\n' '{"before":[["1","a"],["2","b"],["3","c"]],"after":[["3","d"],["4","e"],["1","a"]]}' | vox delta
```

`scope.delta/v1` returns `{"added":["4"],"changed":["3"],"removed":["2"]}`. The two arrays have at most 256 entries each. A pair is exactly two nonempty scalar strings, at most 256 UTF-8 bytes per field, labels unique per side. Added and changed labels follow the new order; removed labels follow the old order. Full result equality, not counts alone, establishes agreement. Use only opaque labels and values in external traffic.

### Independent native worker

The host reads a pinned executable (up to 16 MiB), checks a SHA-256 pin, copies those exact bytes and probes inside Bubblewrap. `--describe` must return this JSON value:

```json
{"method":"scope.delta/v1","features":["correlation","deadline","ordered","strict-result"]}
```

For a normal call stdin is exactly three ASCII lines, each terminated by LF: `method id attempt remaining_ms`, then the before and after sequences of space-separated `label:value` decimal ordinals. Either sequence can be empty. Integers are canonical, positive and at most 512 for ordinals. Keys are stable within this call only. Values encode equality **per key**. No filename, file content or file digest crosses this boundary. A different label with the same value need not get the same ordinal. Example:

```text
scope.delta/v1 00112233445566778899aabbccddeeff 1 26000
1:1 2:2 3:3
3:4 4:5 1:1
```

The reply is the typed call shape with `method` set to `scope.delta/v1` and `result` containing `added`, `changed` and `removed` arrays of **string ordinals**. The host maps back using its own table. The one-shot peer must not require a home, workspace, network, credentials or persistent state. Malformed output, wrong identity, disagreement, timeout and missing containment cannot approve a check. To roll back, explicitly select the reference only; do not change receipts or grants. See [install](../INSTALL.md) and [the acceptance suite](acceptance.md).

## Local MCP profile

The optional stdio process uses newline-delimited JSON-RPC, `initialize` → `notifications/initialized` → `tools/list` or `tools/call`, plus `ping`. Launch via the host's normal command configuration, for example this fragment where the host accepts `mcpServers`:

```json
{"mcpServers":{"scoped-comparison":{"command":"/absolute/path/to/vox","args":["serve","--allow-delta","--quota","4"]}}}
```

`scope_delta` accepts the same two lists as `vox delta`. It has no access to the run ledger or workspace tools. By default nothing is granted. The stdio process is the caller boundary; use a distinct process per approved caller. The parent decides whether to allow the tool; the server separately requires its own launch grant. A rolling per-process quota defaults to four attempts per second. It is not a global quota across restarts. No application data is reflected in errors. Results are reconstructed from the validated input and reference, never arbitrary worker output.

The synchronous server uses a small [MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) subset. It negotiates 2025-11-25, 2025-06-18 or 2024-11-05. The batch-capable 2025-03-26 revision is not offered; send one object per line. No HTTP, account discovery, resources, dynamic tool loading, parallel calls or asynchronous cancellation notifications. Terminate the process to stop an active comparison. Stdio frames are limited to 1 MiB including LF.
