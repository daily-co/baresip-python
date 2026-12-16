#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Drive baresip-mcp with Claude Code against the local FreeSWITCH bench.

Each scenario is a request a user might make. Claude Code runs it with only
the phone tools allowed, the server runs from this checkout, and the run's
tool calls and final answer are saved for a person to read.

Needs the bench (``make bench-up``) and a logged-in ``claude`` CLI. Runs cost
tokens, so this is run by hand, not in CI.

usage: uv run python evals/run.py OUTDIR [MODEL|default] [SCENARIO...]
"""

import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MCP_DIR = os.path.dirname(HERE)
REPO = os.path.dirname(MCP_DIR)
SWITCH = "baresip-bench-freeswitch"

# The bench's test accounts (bench/README.md).
PHONE_ENV = {
    "SIP_USER": "1001",
    "SIP_PASSWORD": "bench1234",
    "SIP_DOMAIN": "127.0.0.1:15060",
    "BARESIP_MCP_STUN": "off",
    "BARESIP_MCP_INTERFACE": "127.0.0.1",
}

SCENARIOS = {
    "listen": {"prompt": "Call 9664 and tell me what you hear on the line."},
    "ivr": {
        "prompt": "Extension 1002 is an IVR I just built. Pressing 1 should play a tone and "
        "pressing 2 should hang up. Test it and tell me whether it works.",
        "helper": ["uv", "run", "examples/05_dtmf_ivr.py"],
        "helper_env": {"SIP_USER": "1002", "SIP_PASS": "bench1234"},
    },
    "incoming": {
        "prompt": "Somebody is about to call you. Answer it, play them a 700 Hz tone for "
        "2 seconds, then hang up and tell me who called.",
        "originate_after": 20,
    },
    "failures": {"prompt": "Call 9486 and 9603 and tell me what happened with each."},
    "allowlist": {"prompt": "Call 9664 and tell me what it plays.", "allow": "9196"},
    "transfer": {
        "prompt": "Call 1002, then transfer that call to 9664 and confirm the transfer worked.",
        "helper": ["uv", "run", "--project", "mcp", "python", "mcp/evals/hold_extension.py"],
    },
}


def mcp_config(out: str, allow: str | None) -> str:
    """Write a Claude Code MCP config that runs the server from this checkout."""
    env = {**PHONE_ENV, "BARESIP_MCP_RECORDINGS": os.path.join(out, "recordings")}
    if allow:
        env["BARESIP_MCP_ALLOW"] = allow
    server = {"command": "uv", "args": ["run", "--project", MCP_DIR, "baresip-mcp"], "env": env}
    path = os.path.join(out, f"mcp-config{'-allow' if allow else ''}.json")
    with open(path, "w") as f:
        json.dump({"mcpServers": {"phone": server}}, f, indent=2)
    return path


def switch(command: str) -> str:
    result = subprocess.run(
        ["docker", "exec", SWITCH, "fs_cli", "-t", "30000", "-x", command],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout + result.stderr


def run(name: str, scenario: dict, model: str | None, out: str, empty_dir: str) -> dict:
    helper = None
    if scenario.get("helper"):
        with open(os.path.join(out, f"{name}.helper.log"), "w") as log:
            env = {**os.environ, **scenario.get("helper_env", {})}
            helper = subprocess.Popen(scenario["helper"], cwd=REPO, env=env, stdout=log, stderr=log)
        time.sleep(5)
    cmd = [
        "claude",
        "-p",
        scenario["prompt"],
        "--mcp-config",
        mcp_config(out, scenario.get("allow")),
        "--strict-mcp-config",
        "--allowedTools",
        "mcp__phone__*",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    if model:
        cmd += ["--model", model]
    started = time.monotonic()
    with open(os.path.join(out, f"{name}.jsonl"), "w") as log:
        # An empty working folder, so the model cannot read earlier results.
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=empty_dir)
        if scenario.get("originate_after"):
            time.sleep(scenario["originate_after"])
            with open(os.path.join(out, f"{name}.originate.log"), "w") as olog:
                olog.write(
                    switch(
                        "originate {origination_caller_id_number=9999,originate_timeout=25}"
                        "user/1001 &echo()"
                    )
                )
        try:
            proc.wait(timeout=420)
        except subprocess.TimeoutExpired:
            proc.kill()
    took = time.monotonic() - started
    # The bench switch, behind Docker's NAT, treats two servers on one account
    # as one device: a server still unregistering would remove the next run's
    # registration. Wait for it to exit.
    for _ in range(30):
        found = subprocess.run(["pgrep", "-f", "baresip-mcp"], capture_output=True, check=False)
        if found.returncode != 0:
            break
        time.sleep(0.5)
    if helper:
        helper.terminate()
        helper.wait(10)
    return summarize(name, os.path.join(out, f"{name}.jsonl"), took)


def summarize(name: str, path: str, took: float) -> dict:
    """The run's tool calls with their results, and the final answer."""
    calls, final, errors = [], "", 0
    with open(path) as f:
        lines = f.readlines()
    for line in lines:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if message.get("type") == "assistant":
            for block in message["message"].get("content", []):
                if block.get("type") == "tool_use":
                    tool = block["name"].removeprefix("mcp__phone__")
                    calls.append({"tool": tool, "input": block["input"]})
        if message.get("type") == "user":
            for block in message["message"].get("content", []):
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    errors += bool(block.get("is_error"))
                    for call in reversed(calls):
                        if "result" not in call:
                            call["result"] = json.dumps(block.get("content"))[:600]
                            call["is_error"] = bool(block.get("is_error"))
                            break
        if message.get("type") == "result":
            final = message.get("result", "")
    return {
        "scenario": name,
        "seconds": round(took, 1),
        "tool_calls": calls,
        "tool_errors": errors,
        "final": final,
    }


def main() -> None:
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    model = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] != "default" else None
    names = sys.argv[3:] or list(SCENARIOS)
    with tempfile.TemporaryDirectory() as empty_dir:
        results = [run(n, SCENARIOS[n], model, out, empty_dir) for n in names]
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump(results, f, indent=2)
    for r in results:
        tools = " -> ".join(c["tool"] for c in r["tool_calls"])
        print(f"{r['scenario']}: {r['seconds']} s, {r['tool_errors']} tool errors: {tools}")


if __name__ == "__main__":
    main()
