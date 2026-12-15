#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The real server process: stdout carries MCP messages and nothing else.

A stray line on stdout, from the native SIP stack or a print, would break the
client's connection, so every line the process writes there must parse as a
JSON-RPC message. The phone starts for real (trunk style, so nothing needs to
answer a registration) and logs at debug level to make any stray output likely.
"""

import json
import os
import signal
import subprocess
import sys
import time

PASSWORD = "stdio-Secret-9"

ENV = {
    "SIP_USER": "1001",
    "SIP_PASSWORD": PASSWORD,
    "SIP_DOMAIN": "127.0.0.1:9",
    "SIP_REG_INTERVAL": "0",
    "BARESIP_MCP_STUN": "off",
    "BARESIP_MCP_INTERFACE": "127.0.0.1",
    "BARESIP_MCP_LOG": "DEBUG",
}

# The handshake today's MCP clients use.
PROTOCOL = "2025-11-25"


def request(proc, msg_id, method, params=None) -> dict:
    proc.stdin.write(
        json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})
        + "\n"
    )
    proc.stdin.flush()
    while True:
        line = proc.stdout.readline()
        assert line, "the server closed stdout"
        message = json.loads(line)  # anything that is not JSON fails here
        assert message.get("jsonrpc") == "2.0"
        if message.get("id") == msg_id:
            return message


def test_stdout_is_only_mcp_and_stdin_closing_ends_the_server():
    proc = subprocess.Popen(
        [sys.executable, "-m", "baresip_mcp"],
        env={**os.environ, **ENV},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        init = request(
            proc,
            1,
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        )
        assert init["result"]["serverInfo"]["name"] == "baresip-mcp"
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        proc.stdin.flush()
        tools = request(proc, 2, "tools/list")["result"]["tools"]
        assert len(tools) == 11
        time.sleep(1)  # let the stack start and log
        listed = request(proc, 3, "tools/call", {"name": "list_calls", "arguments": {}})
        assert "phone_error" not in json.dumps(listed), listed
        dialed = request(
            proc, 4, "tools/call", {"name": "dial", "arguments": {"to": "nobody", "timeout_s": 2}}
        )
        assert dialed["result"]["structuredContent"]["connected"] is False
        proc.stdin.close()
        assert proc.wait(timeout=15) == 0
        rest = proc.stdout.read()
        for line in rest.splitlines():
            json.loads(line)
        stderr = proc.stderr.read()
        assert PASSWORD not in stderr and PASSWORD not in rest
    finally:
        if proc.poll() is None:
            proc.kill()


def test_a_stop_signal_closes_the_phone_cleanly():
    """Clients also stop servers with SIGTERM; the phone must still close, so a
    registered account is unregistered instead of left ringing a dead address."""
    for sig in (signal.SIGTERM, signal.SIGINT):
        proc = subprocess.Popen(
            [sys.executable, "-m", "baresip_mcp"],
            env={**os.environ, **ENV},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            request(
                proc,
                1,
                "initialize",
                {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            )
            time.sleep(1)
            proc.send_signal(sig)
            assert proc.wait(timeout=15) == 0, sig
            assert "runtime closed" in proc.stderr.read(), sig
        finally:
            if proc.poll() is None:
                proc.kill()
