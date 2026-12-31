# Vox Pneuma

**A Linux terminal agent harness for command-line models and local inference servers.**

Use one interface for a question, a pipe, or a multi-turn session. Give the model a list of files only when it needs them. Inspect a proposed change before anything writes to the project.

[Install](INSTALL.md) · [Connect a model](docs/backends.md) · [Code with it](docs/workflow.md) · [Module contracts](docs/contracts.md) · [Security](SECURITY.md) · [Tests](docs/acceptance.md)

## Start here

Linux, Python 3.11 or newer. No runtime packages outside the Python standard library. No account or service is needed for the offline diagnostic.

```sh
pipx install git+https://github.com/M00C1FER/vox-pneuma.git
vox demo
```

`demo` exercises a deterministic two-turn tool loop. **It is not a language model.** There is no bundled model and no automatic download. Bring a server or a trusted, non-interactive program:

```sh
# A local OpenAI-compatible chat endpoint; change the port and served model ID as needed.
vox run --backend openai --url http://127.0.0.1:8080 --model local 'Explain a Unix pipe.'

# Your own Ollama instance, with this model already installed.
vox chat --backend ollama --model qwen2.5:0.5b

# Exercise the external-program boundary without an AI account. This echoes input.
printf 'pipe works\n' | vox run --backend cli --argv '["/bin/cat"]'
```

`vox init` creates a private TOML file with editable examples. `vox doctor -p local` checks configuration without invoking the provider. `vox probe -p local` actually sends a prompt. In a chat, use `/help`, `/clear`, `/status` and `/quit`.

## Work on code without handing over a shell

```sh
cd your-project
scope=$(vox mark src/example.py)
vox run -p local --mode native --scope "$scope" --propose \
  'Read src/example.py. Propose a focused correction, then summarize it.'
vox history
```

No tool-capable model yet? Use the [offline editing exercise](docs/workflow.md) from a source checkout. It stages a known change with no account or network.

For model-assisted edits, use a backend that supports tool calls. `--scope` permits reads of those specific files. `--propose` additionally allows one pending full-file replacement. Neither allows the model to run commands or apply a patch. If a change is proposed, use `vox review RUN_ID`, inspect the diff and, only if satisfied, run `vox apply RUN_ID --approve REVIEW_DIGEST`. Run your own tests. See the [complete coding walkthrough](docs/workflow.md) for a reproducible exercise, rollback and limits.

**Trust boundary:** a configured external CLI is a program running as you. It may have its own network, file and execution privileges. The harness limits its own tools, not those inside a third-party program. Use a plain inference client or a separately confined runtime for untrusted work. Even loopback servers can forward data. Read [SECURITY.md](SECURITY.md) before granting file access.

## What is modular here?

| Part | Operator control |
|---|---|
| Vox: operation and result | Versioned messages, request and attempt correlation, exact reply validation |
| Pneuma: execution conditions | Local grants, remaining time, bounded output, cancellation and step budgets |
| Model connection | Swap an absolute CLI argument vector, Ollama chat, or a loopback chat-completions endpoint by profile |
| Workspace | Explicit file receipts detect source and instruction drift separately. A missing or unsafe receipt cannot authorize access. |
| Comparison | Python reference or reference plus a pinned, isolated Rust worker. Disagreement stops verification. |
| Evidence | Private SQLite run ledger. A model answer is a claim. Matching an output file is not proof that the answer is correct. |
| Observation | `vox status`, `vox status --watch`, `vox history --json`, `vox report > report.html` (offline counts only) |
| Interoperability | Optional `vox serve --allow-delta` exposes just the comparison tool over MCP stdio; no listener |

This is a modular open systems approach, not a microservice stack. A new model does not require a new coordinator. The optional native verifier cannot change the caller's permissions. No background daemon, cloud fallback, scheduler or web application is required.

## Limits and evidence

A single command-line text answer is not an agent tool call. Interactive-only TUIs, arbitrary event streams, every model family and every vendor's tool dialect are **not** automatically supported. [Backend support](docs/backends.md) distinguishes contract tests from live inference. [Acceptance](docs/acceptance.md) explains the numbered Linux gates, including replacement and rollback. For help run `vox -h` or `vox run -h`.

[Contributing](CONTRIBUTING.md) · [Apache License 2.0](LICENSE)
