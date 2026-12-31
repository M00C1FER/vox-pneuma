# Contributing

Use a focused branch. A change is ready when a user can reproduce one success path and at least one refusal or failure through the installed entry point. Include the smallest end-to-end example, not just a mock of your own function.

## Development loop

```sh
git clone https://github.com/M00C1FER/vox-pneuma.git
cd vox-pneuma
git switch -c my-change
python3 --version
python3 -m vox demo
python3 -m unittest discover -s tests -v
```

Use Python 3.11+ and a fresh private `VOX_HOME` when exercising examples. Use synthetic workspaces, not live accounts. Test cases create their own private state. The quick suite skips native coverage when the worker is unavailable; do not describe that as the full gate.

1. Write the failure case first. For a bug show it fails before the fix. Trace the user entry point, real adapter and final disposition.
2. Make the smallest change that preserves the public contract. Reject lossy translations, invalid or late replies and missing isolation. Do not silently escalate grants, restore retired receipts or retry writes.
3. Test success, refusal, malformed input, cancellation and resource cleanup. For an interchangeable module keep the same caller, corpus and receipts; select reference → candidate → reference and compare identities, not just counts.
4. Run the full Linux gate below. Check `git diff --check`, inspect new files and remove generated artifacts, device-specific configuration, payloads and credentials. Update the docs and help text together. If installed, run `ruff format --check vox tests` and `ruff check vox tests`.
5. Build a wheel and test it **outside** the checkout. Use a fresh virtual environment to avoid importing local source by accident. Document exactly which providers and models were really exercised. Never infer backend support from an installed executable.
6. Open a pull request with test output, known limitations, compatibility, security changes and rollback steps. For an interface break introduce a new major and preserve the older profile or document an explicit transition. The operator controls promotion and rollback.

## Full Linux gate

```sh
mkdir -p target
rustc --edition=2021 -D warnings -O workers/delta.rs -o target/delta
export VOX_TEST_WORKER="$PWD/target/delta"
python3 -m unittest discover -s tests -v
python3 tests/gate.py
```

The strict gate fails if any numbered test is absent, duplicated, skipped or expected to fail. It needs working Bubblewrap isolation. The [manual GitHub workflow](https://github.com/M00C1FER/vox-pneuma/actions/workflows/linux.yml) runs on Linux across the documented interpreter matrix and installs a wheel in a separate directory. Run it against the exact reviewed branch, compare the SHA, and inspect each job. Do not grant write permissions, run untrusted code with secrets or disable host restrictions to obtain a green result.

## Source map

- `vox/cli.py`, `vox/agent.py`: commands, session and execution loop.
- `vox/profiles.py`, `vox/clients.py`, `vox/providers.py`, `vox/process.py`: trusted configuration, named client presets, transports, cancellation and bounded I/O. A new preset needs a non-interactive stdin contract, explicit grants, negative tests in `tests/test_clients.py` and a separate report of real-client validation.
- `vox/contract.py`, `vox/delta.py`, `workers/delta.rs`: operation identity, deadlines, reference and isolated worker.
- `vox/workspace.py`, `vox/state.py`: file handoff, review and private state transitions.
- `vox/server.py`: opt-in MCP stdio boundary. `vox/report.py`: offline observation.
- `examples/edit_fixture.py`: deterministic framed adapter for the offline tutorial. `tests/installed.py` runs that tutorial in disposable state. Invoke `python3 -I tests/installed.py` with the freshly installed `vox` first on PATH; it does not import the source tree.

Send original work compatible with the [Apache 2.0 license](LICENSE). Do not attach system prompts, real model responses, user state, keys or unrelated project source.
