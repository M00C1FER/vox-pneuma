"""A deterministic model.turn/v1 example for the disposable calc.py tutorial, not an LLM.

This process only reads stdin and writes stdout. The host owns file access,
grants, step limits, content checks, approval and the actual replacement.
"""

import json
import sys

OLD = "def twice(n):\n    return n + 2\n"
NEW = "def twice(n):\n    return n * 2\n"


def decide(data):
    tools = {t["function"]["name"] for t in data["tools"]}
    if not {"read_file", "propose_file"} <= tools:
        return None
    turns = data["messages"]
    if len(turns) == 2 and turns[-1] == {"role": "user", "content": "exercise"}:
        return {"tool": "read_file", "arguments": {"path": "calc.py"}}
    if turns and turns[-1]["role"] == "tool":
        observed = json.loads(turns[-1]["content"])
        if len(turns) == 4 and observed == {"text": OLD}:
            return {"tool": "propose_file", "arguments": {"path": "calc.py", "text": NEW}}
        if len(turns) == 6 and observed == {"status": "proposal_saved"}:
            return {"answer": "Example staged. Review the multiplication change before applying."}
    return None


def main():
    # The sender for this tutorial is the trusted host, not an arbitrary peer.
    frame = json.load(sys.stdin)
    reply = {k: frame[k] for k in ("method", "id", "attempt")}
    action = None
    if frame["method"] == "model.turn/v1" and 0 < frame["remaining_ms"] <= 3_600_000:
        action = decide(frame["input"])
    if action is None:
        reply["error"] = "operation_failed"
    else:
        reply["result"] = action
    print(json.dumps(reply))


if __name__ == "__main__":
    main()
