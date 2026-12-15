#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Real calls on the FreeSWITCH test switch (`make bench-up` in the repository root).

Run with: pytest -m bench
"""

import asyncio
import os
from array import array
from contextlib import asynccontextmanager

import pytest
from mcp import Client

from baresip_mcp import audio
from baresip_mcp.phone import Phone
from baresip_mcp.server import build_server
from baresip_mcp.settings import Settings

pytestmark = pytest.mark.bench

PORT = os.environ.get("BENCH_SIP_PORT", "15060")
CONTAINER = os.environ.get("BENCH_CONTAINER", "baresip-bench-freeswitch")
ECHO, BUSY = "9196", "9486"


@asynccontextmanager
async def connected(tmp_path):
    settings = Settings(
        user="1003",
        password="bench1234",
        domain=f"127.0.0.1:{PORT}",
        stun_server=None,
        net_interface="127.0.0.1",
        recordings=tmp_path,
    )
    async with Client(build_server(Phone(settings))) as client:
        yield client


async def call(client, name, **arguments):
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return result.structured_content


def near(tones, frequency, tolerance=5):
    return any(abs(t["frequency_hz"] - frequency) <= tolerance for t in tones)


async def test_echo_service_returns_the_tone(tmp_path):
    async with connected(tmp_path) as client:
        dialed = await call(client, "dial", to=ECHO)
        assert dialed["connected"], dialed
        cid = dialed["call_id"]
        played = await call(client, "play_tone", call_id=cid, frequency_hz=1004, seconds=2)
        assert near(played["heard_meanwhile"]["tones"], 1004), played

        path = tmp_path / "prompt.wav"
        samples = array("h")
        samples.frombytes(audio.tone(600, 1.0, 16000))
        audio.write_wav(path, samples, 16000)
        played = await call(client, "play_wav", call_id=cid, path=str(path))
        assert near(played["heard_meanwhile"]["tones"], 600), played

        quiet = await call(client, "record_wav", call_id=cid, seconds=1)
        assert quiet["sound_s"] == 0 and os.path.getsize(quiet["path"]) > 44

        assert (await call(client, "send_dtmf", call_id=cid, digits="123#"))["sent"] == "123#"

        for _ in range(40):  # RTCP reports arrive every few seconds
            status = await call(client, "call_status", call_id=cid)
            if "quality" in status:
                break
            await asyncio.sleep(0.25)
        assert status["quality"]["packets_received"] > 0, status

        ended = await call(client, "hangup", call_id=cid)
        assert ended["state"] == "ended" and ended["ended_because"] == "local_hangup"


async def test_busy_number(tmp_path):
    async with connected(tmp_path) as client:
        dialed = await call(client, "dial", to=BUSY)
    assert dialed["outcome"] == "busy", dialed


async def test_incoming_call_is_answered(tmp_path):
    async with connected(tmp_path) as client:
        await asyncio.sleep(1)  # the registration is in place
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "exec",
            CONTAINER,
            "fs_cli",
            "-x",
            "bgapi originate {origination_caller_id_number=9999}user/1003 &echo()",
            stdout=asyncio.subprocess.DEVNULL,
        )
        assert await asyncio.wait_for(proc.wait(), 10) == 0
        event = await call(client, "wait_for_event", timeout_s=15)
        assert event["event"] == "incoming", event
        answered = await call(client, "answer")
        assert answered["state"] == "connected"
        played = await call(
            client, "play_tone", call_id=answered["call_id"], frequency_hz=700, seconds=1.5
        )
        assert near(played["heard_meanwhile"]["tones"], 700), played
        await call(client, "hangup", call_id=answered["call_id"])
