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

`tests/test_recovery.py` covers live and abandoned ledger locks, finalization under contention and proposal cleanup. `tests/test_stdio.py` checks protocol selection, the encoded line limit including LF, ordinary requests and parse-error recovery. These are additional regressions, not extra numbered gates.

The last CI step runs `tests/installed.py` against the installed wheel, not the source import. It uses [the offline tutorial](workflow.md) with a fixed, non-model adapter in a disposable project. It requires the expected diff before applying it, verifies the resulting bytes and checks that the approval cannot be reused. It never runs generated code.

A passing gate applies only to these cases on the named revision. It is not evidence that every CLI can run unattended, every model can use tools, an external server stopped computing, or an arbitrary program is safe. A provider's configuration check, an actual inference request, a native tool round trip and verified workspace output are different levels of evidence.
