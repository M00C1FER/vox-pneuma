# Install on Linux

## Requirements

- Linux with `/proc`, a normal unprivileged account, Python 3.11+ with `sqlite3`, and Git. Use a private home and a local filesystem. The Python host has no third-party runtime dependencies.
- A loopback model server or trusted CLI for actual inference. None is installed or started for you. `vox demo` works without either.
- Optional verification only: Rust 1.70+ with the standard library, `/usr/bin/bwrap` (Bubblewrap), working unprivileged user, PID and network namespaces, an executable temporary filesystem, and a conventional `/lib` layout. No Cargo downloads. Use the Python-only path if these are not available. Do **not** disable kernel protections or run as root to make verification work.

On Debian or Ubuntu with a sufficiently new Python:

```sh
sudo apt install git pipx python3-venv
pipx ensurepath
```

On Fedora use `sudo dnf install git pipx python3`. On Arch use `sudo pacman -S git python-pipx python`. Open a new terminal if `pipx` changed your PATH. The package manager commands are for prerequisites only; do not use `sudo pip`.

## Option A: isolated command (recommended)

```sh
python3 --version
pipx install git+https://github.com/M00C1FER/vox-pneuma.git
vox --version
vox demo --json
```

If `vox` is already the name of another application, **do not overwrite it**. Use the dedicated environment below and invoke its full path. Check `type -a vox` if a command resolves unexpectedly.

## Option B: dedicated virtual environment

```sh
git clone https://github.com/M00C1FER/vox-pneuma.git
cd vox-pneuma
python3 -m venv "$HOME/.venvs/vox-pneuma"
"$HOME/.venvs/vox-pneuma/bin/python" -m pip install .
"$HOME/.venvs/vox-pneuma/bin/vox" demo
```

Without installing, `python3 -m vox demo` works **from the trusted checkout**. Use the installed entry point elsewhere. Building a wheel requires setuptools; pip may fetch build requirements. With an already prepared build environment, `python3 -m pip wheel --no-deps --no-build-isolation -w dist .` builds offline. To install an already built wheel into a virtual environment use `python -m pip install --no-index --no-deps /absolute/path/to/the.whl`.

## Set up your provider

```sh
vox init
# Edit the file path it prints, then check and contact your chosen model:
vox doctor -p local
vox probe -p local
vox chat -p local
```

The default location is `$HOME/.local/state/vox-pneuma`. To keep an independent project profile, set `VOX_HOME` to an absolute, private path **outside any checkout**, before `init` and for all subsequent commands. The directory must be yours and mode `0700`; the config and ledger must be private, regular single-link files (typically `0600`). Do not share a state directory across users. The program never searches the working directory for profiles. See [connection examples](docs/backends.md).

### When a run is interrupted

The state directory includes reusable `run-N.lock` files. They are normal even after a clean exit: the operating system releases the lock, not the filename. Do not delete, replace or copy over live locks. Stop older writers before upgrading. Opening the ledger for writing reconciles abandoned runs, including older `running` records with no lease, as `unknown` and removes their pending proposals. Read-only observers never perform this cleanup. An `unknown` run is a reason to check the provider and local files, **not** to replay the request.

## Optional Rust comparator

From a reviewed checkout with `rustc` and Bubblewrap already available:

> Some Linux distributions restrict unprivileged namespaces. If Bubblewrap reports `Failed RTM_NEWADDR` when setting up loopback, it cannot create the worker's private network. Ask your administrator about the distribution's `bwrap-userns-restrict` profile for `/usr/bin/bwrap` or use a supported host. Do not turn off AppArmor, share the host network, or use `sudo vox`. The main CLI works without a worker; the full acceptance gate does not.

```sh
mkdir -p target
rustc --edition=2021 -D warnings -O workers/delta.rs -o target/delta
worker="$PWD/target/delta"
sha256sum "$worker"
# Pin the reviewed build's digest separately. For a first local smoke test:
expected=$(sha256sum "$worker" | cut -d ' ' -f 1)
printf '%s\n' '{"before":[["1","a"]],"after":[["1","b"]]}' | \
  vox delta --worker "$worker" --sha256 "$expected"
```

The expected result is `{"added":[],"changed":["1"],"removed":[]}`. Hashing the same binary immediately before running it checks the wiring, **not its origin**. Retain the independently approved digest for subsequent use. Select both flags on `check`, `delta` or `serve`; omit both to use the trusted reference alone. A bad digest, failed sandbox or disagreement never causes an automatic downgrade.

## Upgrade, roll back or remove

- Stop all runs and close observers. Back up the entire private state directory to a private location if needed. No process needs to be left running.
- Check out a reviewed release or commit, build a separate wheel and test it with a fresh `VOX_HOME`. For pipx use `pipx install --force 'git+https://github.com/M00C1FER/vox-pneuma.git@COMMIT'` only after replacing `COMMIT` and checking that the existing app is this project. Retain the previous wheel and state backup for rollback. Never point an older binary at a newer, incompatible database.
- `pipx uninstall vox-pneuma` removes the isolated application. A dedicated environment can be retired separately. Neither uninstall nor `vox retire` purges run history. Inspect the private state directory and remove it manually only if you intend to discard all profiles, proposals and receipts.

## Troubleshooting

| Symptom | Check |
|---|---|
| `not_configured` / `invalid_config` | `vox init`, the profile name, model ID and absolute program path. Do not mix a named profile with a second transport. |
| `unsafe_state` | Ownership, permissions, links, and `VOX_HOME`. Never loosen access to fix this. |
| `unavailable` | `doctor` only checks structure. Use `probe` for a real request. Check the server's loopback port and protocol; for workers check the OS prerequisites. |
| `invalid_reply` | Try `--mode text` without a scope. Check the CLI sends only its answer on stdout, or implement the documented framed adapter. |
| `drift` / `unknown` | Return to the original working directory. Review the changed source and guidance before deliberately creating a new receipt. |
| `expired`, `limit` or `cancelled` | Inspect `vox history`. External work might have occurred. Never retry a side effect solely because a reply is missing. |
