# Connecting a CLI or local language model

A **transport** moves messages. A **mode** declares how replies are interpreted. A successful config check is not evidence that a model can answer, and answering is not evidence that it can call tools.

| Backend | Transport | Modes | Prerequisite |
|---|---|---|---|
| `--agent NAME` | Named coding CLI via stdin, with a fixed argument vector and explicit environment grants | `text`, `tools` | Installed, compatible standalone client |
| `cli` | One fresh process per model turn. stdin by default; stdout is the reply. | `text`, `tools`, `framed` | Absolute executable, no TTY required, exits on one request |
| `openai` | `POST /v1/chat/completions` | `text`, `tools`, `native` | Compatible local server, complete non-streamed response with one choice |
| `ollama` | `POST /api/chat` | `text`, `tools`, `native` | Local Ollama chat server, installed model, `done: true` |

`text` is the default. Only one tool request is accepted per turn. The built-in HTTP transports refuse remote URLs, arbitrary path suffixes and redirects. Vox does not discover proxies, retry requests or fall back to a different transport. An external CLI can have its own network, retries and tools. Loopback is not a guarantee of local inference: check what your server does next.

## Named coding CLIs

Install the standalone command you want to use. A named adapter starts **one fresh, headless process per model turn**. It writes the prompt or conversation to stdin, closes it and reads stdout. It does not drive a full-screen editor, display a sign-in flow, grant blanket tool permission or resume the client’s last session. `vox chat` keeps recent conversation in Vox instead.

```sh
vox agents
vox agents --json
vox doctor --agent copilot
# To avoid discovery, substitute the actual absolute path to a trusted executable:
vox doctor --agent copilot --executable /opt/bin/copilot
```

`agents` checks for runnable files in absolute PATH directories, excluding the current directory and aliases of it. A found filename is **not** a version, signature or login check. Protect PATH, including its symlinks, or set `--executable` explicitly. The child has its own minimal PATH (`/usr/bin:/bin`); a launcher that depends on a shell alias or a version manager may need an absolute wrapper.

| `--agent` | Standalone command | Headless behavior | Primary credential variable | Optional client home |
|---|---|---|---|---|
| `copilot` | [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/automate-copilot-cli/run-cli-programmatically) (`copilot`, not `gh copilot`) | Piped input **without** `-p`; silent, empty tool list, no questions or built-in MCPs; explicit shell, write, read, URL and memory denials | `COPILOT_GITHUB_TOKEN` | `COPILOT_HOME` |
| `claude` | [Claude Code](https://code.claude.com/docs/en/headless) (`claude`) | Print, no session persistence, no built-in tools, bare by default | `ANTHROPIC_API_KEY` | `CLAUDE_CONFIG_DIR` |
| `codex` | [Codex CLI](https://developers.openai.com/codex/non-interactive-mode) (`codex`) | `exec` with stdin, ephemeral, read-only sandbox requested, shell tool and hooks disabled | `CODEX_API_KEY` | `CODEX_HOME` |
| `grok` | [Grok Build](https://docs.grok.com/build/cli/headless-scripting) (`grok`) | One print turn, plain output, `dontAsk` with deny-all requested, no memory, subagents or web search | `XAI_API_KEY` | `GROK_HOME` |

### Account or local provider?

By default Vox passes neither login directories nor credentials. Set credentials using your normal secure mechanism, outside the project. Grant the **variable name**, not the value. A `doctor` command can validate its presence without running the CLI. A `probe`, `chat` or `run` can transmit data and incur charges.

```sh
# Example: check the token grant before sending the short probe.
vox doctor --agent copilot --pass-env COPILOT_GITHUB_TOKEN
vox probe --agent copilot --pass-env COPILOT_GITHUB_TOKEN
vox chat --agent copilot --pass-env COPILOT_GITHUB_TOKEN

# Alternatives for other clients, assuming you already exported the selected key.
vox run --agent claude --pass-env ANTHROPIC_API_KEY 'Explain an exit code.'
vox run --agent codex --pass-env CODEX_API_KEY 'What is a Unix domain socket?'
vox run --agent grok --pass-env XAI_API_KEY 'When would I use a pipe?'
```

For repeated use, `vox init` includes `-p copilot`, `-p claude`, `-p codex` and `-p grok` profiles that explicitly request the primary credential above. Existing configs are not modified. For example, add this distinct profile to your private TOML file and use `vox chat -p reviewer`:

```toml
[profiles.reviewer]
agent = "copilot"
pass_env = ["COPILOT_GITHUB_TOKEN"]
```

- **Already signed in?** If supported by that version and auth method, use a dedicated client home in place of a key. For example, set `CODEX_HOME` to an existing, absolute, private client directory authenticated separately, then use `vox doctor --agent codex --pass-env CODEX_HOME`. `doctor` checks the directory, not the login. Keychains and browser flows may not work under a temporary HOME. A client can modify its own directory. Review it for settings, hooks and extensions first.
- **Claude Code:** when you explicitly grant `CLAUDE_CONFIG_DIR` or `CLAUDE_CODE_OAUTH_TOKEN`, the adapter uses `--safe-mode` instead of `--bare`, which ignores subscription login. `ANTHROPIC_BASE_URL` selects an alternative service. Never send a real key to an unverified service.
- **GitHub Copilot CLI:** `GH_TOKEN` and `GITHUB_TOKEN` are alternatives if [supported by your account](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli). Grant only one. For a [custom model](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/use-byok-models), configure the `COPILOT_PROVIDER_*` variables for your client version. Offline mode skips GitHub authentication; it is not a network sandbox.
- **Codex CLI:** `--local-provider ollama` or `--local-provider lmstudio` requires `--model`. This selects `--oss` and rejects account or client-home grants. Only `OLLAMA_NO_CLOUD` may be passed in that mode. Start the server first. For Ollama, copy the **exact** model tag from `ollama list`, including `:latest` if present. Codex can ask Ollama to pull a model when the name is not an exact match. `OLLAMA_NO_CLOUD` is not a download firewall. Use OS network isolation if that matters.
- **Grok Build:** this preset targets the official `grok` client, not similarly named community programs. The optional `GROK_MODELS_BASE_URL`, `GROK_MODELS_LIST_URL` and `GROK_XAI_API_BASE_URL` variables are [client settings](https://docs.grok.com/build/settings/reference). A compatible API and matching model ID are required. One turn does not imply one HTTP request: the client can also request a session title. The preset lists only the disabled web search tool, then excludes it; an empty tool argument alone did not suppress the default set in the tested version.

```sh
# Local Codex example. Substitute a model name that is present on your server.
vox run --agent codex --local-provider ollama --model small:latest --timeout 600 'What is stdin?'
```

CLI startup and the client’s own instructions count toward the time limit. On a CPU-only server even a short question can require thousands of input tokens. Start with adequate context and set `--timeout 600` if the default 120 seconds is too short; this is a whole-request limit, not a per-tool limit.

**`--steps` limits Vox turns, not provider calls or cost.** In one local Codex tools trial, a single client invocation made six Responses requests before it failed. Even HTTP 200 did not guarantee a usable reply. Set separate spending or request limits at the provider when needed.

Named clients accept `text` or `tools`, not `native` or `framed`. Start with `text`. In `tools` the model must emit Vox’s exact JSON format, not the vendor’s own tool syntax. Client flags are not confinement. The capabilities in a Vox receipt apply only to calls handled by Vox. To avoid sending files to a remote service, use a separately verified local provider and appropriate OS isolation.

`--agent`, `--backend` and `-p` are alternative selectors. Do not mix them. Use `--model` to choose a specific client model if supported. `--pass-env` is repeatable, but the named adapters reject variables outside their respective lists, blanks and duplicates. For versions requiring other flags, select an explicit [generic CLI](#one-shot-cli) rather than changing permissions or relying on automatic fallback.

### Copilot with an existing local model

Use the standalone `copilot` program with a compatible chat-completions server. No GitHub login is passed. Choose the origin without `/v1` or an endpoint path. Replace the model IDs below with ones your server already has.

```sh
# A chat-completions service such as llama-server, with model alias local.
vox doctor --agent copilot --url http://127.0.0.1:8080 --model local
vox run --agent copilot --url http://127.0.0.1:8080 --model local --timeout 600 'What is stdin?'

# Ollama’s compatible endpoint. Use the exact name from ollama list.
vox chat --agent copilot --url http://127.0.0.1:11434 --model small:latest --timeout 600
```

This is distinct from `--backend openai`: the **Copilot process** constructs the request. Vox sets `COPILOT_OFFLINE=true`, `COPILOT_PROVIDER_BASE_URL` to the validated loopback origin plus `/v1`, `COPILOT_PROVIDER_WIRE_API=completions` and `COPILOT_MODEL` to the explicit model. Supplying `--url` here requires `--model` and disallows **all** `--pass-env` grants, including account credentials, client directories and provider keys. This path requires a server that accepts unauthenticated local requests. An offline flag is not OS-level isolation.

`vox init` supplies this optional profile. If you already have a config, add it yourself under a unique name:

```toml
[profiles.copilot_local]
agent = "copilot"
url = "http://127.0.0.1:8080"
model = "local"
```

### Other local client endpoints

These are **alternatives**, not prerequisites. They assume a trusted local server, the model ID `local`, and a client version supporting the variables below. The test server used port `18080`. The dummy values satisfy the clients’ key checks; the server must accept unauthenticated local requests. The assignments apply to that command only. **Never substitute a real key for these examples.**

```sh
# Claude Code: a server that implements the Messages API, not just Chat Completions.
ANTHROPIC_BASE_URL=http://127.0.0.1:18080 ANTHROPIC_API_KEY=offline-local-fixture \
  vox run --agent claude --model local --timeout 600 \
  --pass-env ANTHROPIC_BASE_URL --pass-env ANTHROPIC_API_KEY 'What is stdin?'

# Grok Build: the client takes API bases including /v1. The client may make extra requests.
GROK_XAI_API_BASE_URL=http://127.0.0.1:18080/v1 GROK_MODELS_BASE_URL=http://127.0.0.1:18080/v1 \
  XAI_API_KEY=offline-local-fixture vox run --agent grok --model local --timeout 600 \
  --pass-env GROK_XAI_API_BASE_URL --pass-env GROK_MODELS_BASE_URL --pass-env XAI_API_KEY 'What is stdin?'
```

These are settings passed to external programs, **not** network restrictions enforced by Vox. Check endpoint logs with synthetic prompts first. If everything must stay on-device, isolate the client and server together at the OS level. If you only need local inference, the [direct HTTP transports](#loopback-apis) avoid client-specific prompts, tool definitions and background requests.

## Profiles

`vox init` creates a TOML file. Edit it in your private state directory. The `default` entry is optional if you always pass `-p`. Sample:

```toml
default = "local"

[profiles.local]
backend = "openai"
model = "local"
url = "http://127.0.0.1:8080"
mode = "text"

[profiles.ollama]
backend = "ollama"
model = "qwen2.5:0.5b"
url = "http://127.0.0.1:11434"

[profiles.batch]
backend = "cli"
argv = ["/absolute/path/to/inference-client", "--quiet", "--stdin"]

[profiles.argument]
backend = "cli"
argv = ["/absolute/path/to/client", "--plain", "--", "{prompt}"]
```

The last two entries illustrate **templates**. Consult your command's help; `--quiet`, `--plain`, `--stdin` and `--` are not universal flags. Replace executables, arguments, port and model IDs with actual local values. Put the whole argument vector in `argv`, not a shell command. Profile selection cannot silently merge a different CLI path or URL. You may override `--model` on a server or named agent profile or `--mode` on any compatible profile.

### One-shot CLI

```sh
vox doctor -p batch
vox probe -p batch
vox run -p batch 'Summarize a POSIX pipeline.'
printf 'Hello from stdin\n' | vox run --backend cli --argv '["/bin/cat"]'

# Example with a running Ollama server. Substitute the absolute binary path
# and an exact installed model name. The vendor CLI may fetch missing models.
OLLAMA_NO_CLOUD=1 vox run --backend cli --pass-env OLLAMA_NO_CLOUD \
  --argv '["/opt/ollama/bin/ollama","run","small:latest","--nowordwrap"]' 'What is stdin?'
```

- The first plain request is sent verbatim, without an added newline, then stdin closes. Further chat turns are serialized as a role-labelled transcript. Each process receives a fresh temporary working directory, private temporary HOME, minimal PATH, UTF-8 locale, no-color hints and no inherited provider credentials by default. stderr is discarded. Keep diagnostics off stdout.
- `{prompt}` must be exactly one whole argument and **is only allowed in text mode**. stdin is empty in this mode. Use an argument terminator if supported. Prompt arguments, including earlier chat turns, may be visible to other local processes. Prefer stdin, and never use a placeholder as shell source or an interpreter's `-c` program. Both CLI tool modes require stdin so file observations do not enter the process argument list.
- Only explicitly named variables pass through, e.g. `--pass-env MODEL_PATH` or `pass_env = ["MODEL_PATH"]`. Inheriting HOME, PATH, dynamic-loader variables or auth material can change execution or expose sensitive data. Use dedicated minimal profiles.
- A nonzero exit, empty answer, invalid UTF-8 or over-limit response fails. A zero exit with prose is **not** a typed result. Full-screen chat apps, JSONL progress streams, commands requiring interactive confirmation and proprietary session protocols need a non-interactive mode or a translator you control.

### Loopback APIs

Use the **origin only**: `http://127.0.0.1:PORT` or `http://[::1]:PORT`. The endpoint path is supplied by the selected transport. No `localhost` hostname, URL credentials or external addresses. For a local server requiring a bearer header set `key_env = "LOCAL_MODEL_KEY"` in its profile and provide the value to the parent process outside the repository. Never put the credential itself into TOML, example commands or the model prompt.

```sh
vox run --backend openai --url http://127.0.0.1:8080 --model local 'What is a file descriptor?'
vox run --backend ollama --model qwen2.5:0.5b 'What does stdin mean?'
```

A matching chat-completions interface can cover many local runtimes, including those serving GGUF models. It does **not** implement the Responses, Completions, embeddings, or arbitrary vendor event APIs. The model ID must exist on that server. `native` needs a compatible tool-call parser and the right model template. Partial, truncated, refused and ambiguous responses are not final answers.

## Tool dialects

- `text`: no tools. An answer that looks like a tool request stays text.
- `native`: standard function declarations over one of the HTTP transports. The OpenAI-compatible variant expects a call ID and JSON-string arguments. The Ollama variant uses an argument object. The host appends a tool result in the same dialect and calls the same backend again.
- `tools`: text must be exactly `{"answer":"..."}` or `{"tool":"read_file","arguments":{"path":"src/file.py"}}`. No Markdown fences. For a CLI, the input is JSON with `messages` and `tools`. For emulated HTTP, the tool rules are in the system message and the host sends the observation in a `user` message whose JSON content has the single key `untrusted_tool_result`. CLI observations instead appear in the JSON transcript with role `tool`. Neither is a new instruction. Only `native` uses the HTTP function-call protocol. The optional `propose_file` takes `path` and `text`. All paths must already be granted.
- `framed`: generic CLI stdin and stdout use the correlated `model.turn/v1` contract in [contracts](contracts.md). This is for writing your own adapters. Any programming language can implement it; a compiler on PATH is not evidence of support.

## Validate a new backend

1. Check `vox doctor` for the selected profile. It does not run the command or contact the server.
2. Use `vox probe` with a harmless input and check the actual answer and provider logs. Paid or networked commands can incur costs. There is no implicit account use.
3. Test stdin, newline handling, Unicode, missing files and cancellation. Use `--json` for structured output; `--events` is an event log including the final answer, not token streaming.
4. Only then try the [disposable scoped workflow](workflow.md). If a model cannot follow a tool dialect, return to text mode explicitly. No unsupported tool request is converted into an ordinary success.

See [verification scope](acceptance.md) for the automated checks and the [local compatibility matrix](acceptance.md#local-compatibility-checks) for separate real-client and model results.
