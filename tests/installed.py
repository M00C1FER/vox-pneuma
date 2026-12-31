"""Exercise the installed command outside a checkout with a deterministic fixture."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    exe = shutil.which("vox")
    if not exe:
        raise SystemExit("Install the wheel in a fresh environment first.")
    fixture = Path(__file__).resolve().parents[1] / "examples" / "edit_fixture.py"
    command = json.dumps([sys.executable, "-ISB", str(fixture)])
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        project = directory / "workspace"
        project.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env.update(HOME=tmp, VOX_HOME=str(directory / "state"))

        def vox(*args, rc=0, error=None):
            p = subprocess.run(
                [exe, *args],
                cwd=project,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if p.returncode != rc:
                raise RuntimeError((args[0], rc, p.returncode, p.stderr[:300]))
            if error is not None and p.stderr.strip() != f"vox: {error}":
                raise RuntimeError((args[0], error, p.stderr[:300]))
            return p.stdout

        def require(condition, message):
            if not condition:
                raise RuntimeError(message)

        names = [row["name"] for row in json.loads(vox("agents", "--json"))]
        require(names == ["claude", "codex", "copilot", "grok"], "missing CLI adapter")
        require(not (directory / "state").exists(), "discovery touched state")
        recorder = directory / "test-client"
        recorder.write_text(
            "#!/usr/bin/python3 -I\nimport sys\n"
            "if '--silent' not in sys.argv or '-p' in sys.argv: sys.exit(1)\n"
            "if '*' in sys.argv or sys.argv[sys.argv.index('--available-tools') + 1] != '': sys.exit(1)\n"
            "print(sys.stdin.read())\n"
        )
        recorder.chmod(0o700)
        reply = vox("run", "--agent", "copilot", "--executable", str(recorder), "stdin check")
        require(reply == "stdin check\n", "installed CLI adapter did not use stdin")

        original = "def twice(n):\n    return n + 2\n"
        expected = "def twice(n):\n    return n * 2\n"
        target = project / "calc.py"
        target.write_text(original)
        scope = vox("mark", "calc.py").strip()
        # Unlike the framed tutorial, this adapter requests the missing grant anyway.
        ungranted = r"""
import json
import sys

tools = json.load(sys.stdin)["tools"]
if [tool["function"]["name"] for tool in tools] != ["read_file"]:
    sys.exit(1)
print(json.dumps({"tool": "propose_file", "arguments": {"path": "calc.py", "text": "new\n"}}))
"""
        negative = json.dumps([sys.executable, "-ISB", "-c", ungranted])
        attempt = ["run", "--backend", "cli", "--mode", "tools", "--argv", negative]
        vox(*attempt, "--scope", scope, "exercise", rc=2, error="denied")
        require(target.read_bytes() == original.encode(), "a denied proposal changed the workspace")

        args = ["run", "--backend", "cli", "--mode", "framed", "--argv", command, "--scope", scope]
        vox(*args, "exercise", rc=2)
        require(target.read_text() == original, "an ungranted edit changed the workspace")
        data = vox(*args, "--events", "--propose", "exercise")
        events = [json.loads(line) for line in data.splitlines()]
        calls = [e["name"] for e in events if e["event"] == "tool"]
        require(calls == ["read_file", "propose_file"], "unexpected tool sequence")
        result = events[-1]
        require(result["proposal"] and result["status"] == "claimed", "no staged edit")
        key = result["id"]
        review = json.loads(vox("review", key, "--json"))
        require("+    return n * 2\n" in review["diff"], "incorrect diff")
        require(target.read_text() == original, "proposal changed file before approval")
        vox("apply", key, "--approve", "incorrect", rc=2)
        require(target.read_text() == original, "invalid approval accepted")
        # This is a throwaway fixture, never a model patch. Verify exact proposed bytes
        # before running the apply path; never execute proposed code in this test.
        expected_diff = "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def twice(n):\n-    return n + 2\n+    return n * 2\n"
        require(review["diff"] == expected_diff, "unexpected proposal")
        vox("apply", key, "--approve", review["approval"])
        require(target.read_text() == expected, "wrong replacement")
        require(json.loads(vox("check", scope, rc=3))["status"] == "drift", "missing drift")
        vox("apply", key, "--approve", review["approval"], rc=2)
        vox("retire", scope)
        require(json.loads(vox("check", scope, rc=2))["status"] == "unknown", "receipt survived")
        print(
            "Installed command: grant refusal, read, stage, review, apply, drift and retirement passed"
        )


if __name__ == "__main__":
    main()
