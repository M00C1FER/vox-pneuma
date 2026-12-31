# A full edit cycle

The agent is a terminal client, not a background job. Start in a clean, disposable Git worktree. Use a locally available, tool-capable model, or follow the offline path with no model at all. Do not experiment on uncommitted work.

For the **offline path**, from the root of the downloaded source with `vox` already installed, save the absolute path to the [example adapter](../examples/edit_fixture.py) before changing directories:

```sh
fixture=$(python3 -c 'import json, pathlib, sys; print(json.dumps([sys.executable, "-ISB", str(pathlib.Path("examples/edit_fixture.py").resolve(strict=True))]))')
```

## 1. Establish the baseline

```sh
work=$(mktemp -d)
cd "$work"
git init -q
printf 'def twice(n):\n    return n + 2\n' > calc.py
printf 'from calc import twice\nassert twice(5) == 10\n' > check.py
git add calc.py check.py
git -c user.name=Example -c user.email=test@example.invalid commit -qm baseline
python3 -B check.py
```

That last command should fail. The two files are an intentionally broken exercise; the correct result for `twice(5)` is `10`. No provider is involved yet.

## 2. Grant the smallest useful scope

```sh
scope=$(vox mark calc.py)
vox check "$scope"
```

The receipt covers `calc.py` and tracks applicable `AGENTS.md` files starting at the directory where you ran `mark`, through the selected file's parent. It checks content, not Git status or file timestamps. Instructions are checked for drift, **not automatically sent to the model**. The unselected test is not a tool input. Read the project rules yourself and include constraints in your request.

## 3. Request one proposal

Choose **one** path. With a model, replace `local` with your own profile:

```sh
vox doctor -p local
vox run -p local --scope "$scope" --mode native --propose --events \
  'Use read_file for calc.py. The test expects twice(5) == 10. Use propose_file once to replace the complete file, keeping its trailing LF. Then explain the change.'
vox history
```

Alternatively, use the **offline path**. This deterministic program requests a read of `calc.py`, stages a change only for the exact example text, then confirms staging. It cannot solve other problems. It demonstrates the same permissions and review process without running a model.

```sh
vox run --backend cli --argv "$fixture" --mode framed --scope "$scope" --propose --events exercise
```

`--events` emits request/step and tool-name events plus the answer, **not** raw file-tool replies. The final `proposal` flag tells you if a replacement is pending. A model may decline, answer directly, or not support tool calling. If the endpoint is text-only, try `--mode tools` with a model that reliably follows exact JSON instructions. Do not assume a textual patch has been staged. The host does not execute answers as shell commands.

### If you use a coding CLI

For a text-only opinion, pipe only the code you intend to share. The following sends the disposable example to an installed GitHub Copilot CLI with a [local model](backends.md#copilot-with-an-existing-local-model). It does **not** grant file access through Vox, stage a change or run the answer. Read the output as a suggestion. A third-party executable still has its own privileges.

```sh
printf '%s\n' 'Correct the Python function so twice(n) returns twice the input for every integer. Keep the signature and indentation. Reply only with the two lines of Python, no Markdown or explanation.' '' 'def twice(n):' '    return n + 2' | \
  vox run --agent copilot --url http://127.0.0.1:8080 --model local --timeout 600
```

For a proposal through a named CLI, you need a model that can follow the [strict JSON dialect](backends.md#tool-dialects). The small local models in the [client trials](acceptance.md#coding-through-a-named-cli) did not complete this step. To check a different model, try the following **instead of** the native or offline path, with the same receipt and a compatible server. A failed request is not retried through a different backend.

```sh
vox run --agent copilot --url http://127.0.0.1:8080 --model local --timeout 840 \
  --mode tools --steps 5 --scope "$scope" --propose --events \
  'Use read_file on calc.py first. Then call propose_file with the full contents of calc.py, replacing only the + operator by *. Keep the same indentation and trailing newline. When the tool confirms the proposal, reply only STAGED.'
```

If the command fails or reports no pending proposal, **stop here**. A human-readable answer is not a tool call. Use the offline exercise or a model with [tested native tool support](acceptance.md#local-model-results) to practice review and apply.

## 4. Review and apply deliberately

```sh
vox review RUN_ID
vox check "$scope"
vox apply RUN_ID --approve REVIEW_DIGEST
```

Substitute the full ID and digest. The digest binds this run, receipt, path, prior bytes and proposed bytes. It is a confirmation, not a signature. **Never pipe review output directly into apply.** Close background writers while applying. A change to a selected file or instruction invalidates the review. A failed apply after the proposal is consumed needs inspection, not a blind retry.

## 5. Verify and decide

```sh
git diff --check
git diff -- calc.py
python3 -B check.py
vox check "$scope"  # expected: drift, exit 3, since the old baseline is immutable
vox retire "$scope"
```

Review the actual test output. To accept, commit only the reviewed file. To abandon the applied example, `git restore -- calc.py` discards the change **only in this disposable, previously clean example**. In a real project preserve any unrelated work. If you choose not to apply a proposal, retiring that receipt discards proposals attached to it. Start with a new receipt after intentionally changing the baseline.

## Answer files are a different kind of evidence

```sh
run_id=$(python3 -c 'import uuid; print(uuid.uuid4().hex)')
vox run -p local --id "$run_id" 'Describe a unit test in one sentence.' > answer.txt
vox attest "$run_id" answer.txt
```

`attest` checks the exact printable UTF-8 answer including its terminal LF against the claim from that attempt. It does not execute `answer.txt`, audit the model, prove authorship, or mark a code test as passed. Use plain output, not an event stream. Repeating a matching attestation is a no-op; conflicting evidence is rejected.
