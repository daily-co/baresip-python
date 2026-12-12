"""A dial whose INVITE cannot be sent leaves no call behind.

The kernel refuses some sends at once: a firewall rule that drops the
packet (EPERM), or an INVITE too large for one UDP packet (EMSGSIZE),
which is what these tests use because it needs no privilege. The stack
has built the call by then and reported it, so the dial's failure has to
end it as well.
"""

import asyncio
import json

import pytest

lib = pytest.importorskip("baresip._native").lib

from baresip import Account, BaresipError, Config, Event
from baresip.runtime import Runtime
from baresip.ua import UserAgent

pytestmark = pytest.mark.asyncio

# Nothing listens here, and nothing has to: the INVITE never leaves.
TARGET = "sip:x@127.0.0.1:9"
# A header that makes the INVITE larger than a UDP packet can be.
TOO_LARGE = {"X-Padding": "a" * 70000}


async def live_calls(runtime: Runtime) -> int:
    _, payload = await runtime.cmd(lib.BP_CMD_TEST_HANDLE_COUNT)
    return json.loads(payload).get("call", 0)


async def started():
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1"))
    agent = await UserAgent.create(
        runtime, Account(user="caller", password="", domain="127.0.0.1", reg_interval=0)
    )
    return runtime, agent


async def test_a_dial_that_cannot_be_sent_fails_and_leaves_no_call():
    runtime, agent = await started()
    try:
        with pytest.raises(BaresipError, match="dial failed"):
            await agent.dial(TARGET, headers=TOO_LARGE)
        assert await live_calls(runtime) == 0
        # The agent still places a call that can be sent.
        call = await agent.dial(TARGET)
        assert await live_calls(runtime) == 1
        await call.hangup()
    finally:
        await runtime.close()


async def test_a_dial_that_cannot_be_sent_reports_its_call_as_closed():
    runtime, agent = await started()
    seen = []
    runtime.subscribe(seen.append)
    try:
        with pytest.raises(BaresipError):
            await agent.dial(TARGET, headers=TOO_LARGE)
        await asyncio.sleep(0.1)
    finally:
        await runtime.close()
    of_calls = [e for e in seen if e.call]
    assert of_calls, "the stack reported no call for the dial"
    # Every event is of the one call, and the last says it is over.
    assert len({e.call for e in of_calls}) == 1
    assert of_calls[-1].event is Event.CALL_CLOSED
    assert [e.event for e in of_calls].count(Event.CALL_CLOSED) == 1


async def test_dials_that_cannot_be_sent_do_not_add_up():
    runtime, agent = await started()
    try:
        for _ in range(20):
            with pytest.raises(BaresipError, match="dial failed"):
                await agent.dial(TARGET, headers=TOO_LARGE)
        assert await live_calls(runtime) == 0
    finally:
        await runtime.close()


async def test_a_failed_dial_leaves_the_agents_other_call_alone():
    runtime, agent = await started()
    seen = []
    runtime.subscribe(seen.append)
    try:
        call = await agent.dial(TARGET)
        assert await live_calls(runtime) == 1
        with pytest.raises(BaresipError, match="dial failed"):
            await agent.dial(TARGET, headers=TOO_LARGE)
        await asyncio.sleep(0.1)
        # Only the failed dial's call ended; the first is still up.
        assert await live_calls(runtime) == 1
        closed = [e.call for e in seen if e.event is Event.CALL_CLOSED]
        assert len(closed) == 1 and closed[0] != call.handle
        await call.hangup()
    finally:
        await runtime.close()
