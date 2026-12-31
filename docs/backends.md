# Connecting a CLI or local language model

A **transport** moves messages. A **mode** declares how replies are interpreted. A successful config check is not evidence that a model can answer, and answering is not evidence that it can call tools.

| Backend | Transport | Modes | Prerequisite |
|---|---|---|---|
| `cli` | One fresh process per model turn. stdin by default; stdout is the reply. | `text`, `tools`, `framed` | Absolute executable, no TTY required, exits on one request |
| `openai` | `POST /v1/chat/completions` | `text`, `tools`, `native` | Compatible local server, complete non-streamed response with one choice |
| `ollama` | `POST /api/chat` | `text`, `tools`, `native` | Local Ollama chat server, installed model, `done: true` |

`text` is the default. Only one tool request is accepted per turn. No remote URLs, arbitrary HTTP path suffixes, proxy configuration, redirects, automatic transport fallback, or automatic retries. Loopback is not a guarantee of local inference: check what your server does next.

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

The last two entries illustrate **templates**. Consult your command's help; `--quiet`, `--plain`, `--stdin` and `--` are not universal flags. Replace executables, arguments, port and model IDs with actual local values. Put the whole argument vector in `argv`, not a shell command. Profile selection cannot silently merge a different CLI path or URL. You may override `--model` on a server profile or `--mode` on any compatible profile.

### One-shot CLI

```sh
vox doctor -p batch
vox probe -p batch
vox run -p batch 'Summarize a POSIX pipeline.'
printf 'Hello from stdin\n' | vox run --backend cli --argv '["/bin/cat"]'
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
- `tools`: text must be exactly `{"answer":"..."}` or `{"tool":"read_file","arguments":{"path":"src/file.py"}}`. No Markdown fences. For a CLI, the input is JSON with `messages` and `tools`. For HTTP, the tool rules are in the system message. The host sends the observation in a `user` message whose JSON content has the single key `untrusted_tool_result`. That data is not a new instruction. Only `native` uses the HTTP function-call protocol. The optional `propose_file` takes `path` and `text`. All paths must already be granted.
- `framed`: CLI stdin and stdout use the correlated `model.turn/v1` contract in [contracts](contracts.md). This is for writing your own adapters. Any programming language can implement it; a compiler on PATH is not evidence of support.

## Validate a new backend

1. Check `vox doctor` for the selected profile. It does not run the command or contact the server.
2. Use `vox probe` with a harmless input and check the actual answer and provider logs. Paid or networked commands can incur costs. There is no implicit account use.
3. Test stdin, newline handling, Unicode, missing files and cancellation. Use `--json` for structured output; `--events` is an event log including the final answer, not token streaming.
4. Only then try the [disposable scoped workflow](workflow.md). If a model cannot follow a tool dialect, return to text mode explicitly. No unsupported tool request is converted into an ordinary success.

See [verification scope](acceptance.md) for what the suite actually tests.
