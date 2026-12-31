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
pipx install git+https://github.com/M00C1FER/vox-pneuma.git@v0.1.0
vox --version
vox demo --json
```

If `vox` is already the name of another application, **do not overwrite it**. Use the dedicated environment below and invoke its full path. Check `type -a vox` if a command resolves unexpectedly.

## Option B: dedicated virtual environment

```sh
git clone --branch v0.1.0 --single-branch https://github.com/M00C1FER/vox-pneuma.git
cd vox-pneuma
python3 -m venv "$HOME/.venvs/vox-pneuma"
"$HOME/.venvs/vox-pneuma/bin/python" -m pip install .
"$HOME/.venvs/vox-pneuma/bin/vox" demo
```

Without installing, `python3 -m vox demo` works **from the trusted checkout**. Use the installed entry point elsewhere. Building a wheel requires setuptools 77.0.3 or newer; pip may fetch build requirements. With an already prepared build environment, `python3 -m pip wheel --no-deps --no-build-isolation -w dist .` builds offline. To install an already built wheel into a virtual environment use `python -m pip install --no-index --no-deps /absolute/path/to/the.whl`.

### Install a release wheel without Git

Download `vox_pneuma-0.1.0-py3-none-any.whl` and `SHA256SUMS` from the [same release](https://github.com/M00C1FER/vox-pneuma/releases/tag/v0.1.0) into an empty directory. From there, choose **one** path. A checksum detects corruption, not a compromised publisher.

**Online with pipx.** A first install may need the network to prepare pipx’s shared copy of pip, even though Vox itself has no Python runtime dependencies.

```sh
sha256sum --check --strict SHA256SUMS && \
  pipx install ./vox_pneuma-0.1.0-py3-none-any.whl && \
  vox --version
```

**Offline with Python.** This needs the system’s `venv` support and bundled pip, not an existing pipx environment. Use the explicit path when you run Vox.

```sh
sha256sum --check --strict SHA256SUMS && \
  python3 -m venv .venv && \
  .venv/bin/python -m pip install --no-index --no-deps ./vox_pneuma-0.1.0-py3-none-any.whl && \
  .venv/bin/vox --version
```

**Offline with pipx.** Use this only if `pipx install --help` lists `--skip-maintenance` (tested with pipx 1.22.0). Without that flag a fresh pipx can try to upgrade its own pip and fail under `--no-index` before it installs Vox. If your version lacks the flag, use the virtual environment above.

```sh
sha256sum --check --strict SHA256SUMS && \
  pipx install --skip-maintenance ./vox_pneuma-0.1.0-py3-none-any.whl --pip-args="--no-index --no-deps" && \
  vox --version
```

The pure Python wheel still requires Linux. It does not install the optional Rust worker, vendor clients or model weights.

## Set up your provider

### Install a client separately

Vox does not install or update vendor software. Pick the standalone Linux command you intend to trust; do not install all four just to try Vox.

| Client | Command to look for | Linux setup |
|---|---|---|
| GitHub Copilot CLI | `copilot` (not `gh copilot`) | [GitHub installation and OpenSSL prerequisites](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli) |
| Claude Code | `claude` | [Claude Code quickstart](https://code.claude.com/docs/en/quickstart) |
| Codex CLI | `codex` | [Codex CLI installation](https://developers.openai.com/codex/cli/) |
| Grok Build | `grok` | [Grok terminal install](https://docs.grok.com/build/overview#install) |

```sh
vox agents
vox doctor --agent copilot
```

`agents` only checks executable paths. A missing client does not block the others. Substitute the client name you chose. If its directory is not on PATH, use `vox doctor --agent copilot --executable /absolute/path/to/copilot` and the same override on `run` or `chat`. Check the binary and version yourself before passing any account variables. See [tested versions and limitations](docs/acceptance.md#local-compatibility-checks).

Choose an explicit auth or local-provider configuration in [CLI setup](docs/backends.md#named-coding-clis). A normal interactive login may live outside Vox’s temporary HOME.

### Connect directly to a local model

**Prefer local inference?** Start the server yourself. Select a model you have already installed:

```sh
vox init
# Edit the file path it prints, then check and contact your chosen model:
vox doctor -p local
vox probe -p local
vox chat -p local
```

To keep the GitHub Copilot CLI in the loop but use a local model, choose `-p copilot_local` instead of `-p local`. The sample expects the standalone `copilot` executable and a chat-completions server at `http://127.0.0.1:8080` serving model `local`. Edit `url` and `model` to match your server. This profile grants no account or login directory. [Local Copilot setup](docs/backends.md#copilot-with-an-existing-local-model) also works without creating a config.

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
| `unavailable` | Check `vox agents`, `--executable`, any requested environment variables or the server port. `doctor` never sends a request; `probe` does. For workers check the OS prerequisites. |
| `operation_failed` | Check the installed CLI version, its headless flags and the chosen auth method. Test the client separately with harmless input. Vox discards child stderr and does not retry. |
| `invalid_reply` | Try `--mode text` without a scope. Check the CLI sends only its answer on stdout, or implement the documented framed adapter. |
| `drift` / `unknown` | Return to the original working directory. Review the changed source and guidance before deliberately creating a new receipt. |
| `expired`, `limit` or `cancelled` | Inspect `vox history`. External work might have occurred. Never retry a side effect solely because a reply is missing. |
