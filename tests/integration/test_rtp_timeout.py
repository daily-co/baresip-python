#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The no-audio timeout against the FreeSWITCH bench (`make bench-up` first).

The switch gives the far ends the timeout is for: one that goes dead
(the container is frozen), one that never sends audio (a parked
channel), and one that is slow to send audio after a hold.

    pytest -m bench tests/integration/test_rtp_timeout.py
"""

import asyncio
import os
import subprocess
import time
import uuid

import pytest

pytest.importorskip("baresip._native")

from test_telephony_gates import CONTAINER, capture_sip_trace, fs_cli

from baresip import Account, CloseCause, Config, Event
from baresip.runtime import Runtime
from baresip.ua import UserAgent

pytestmark = pytest.mark.bench

DOMAIN = f"127.0.0.1:{os.environ.get('BENCH_SIP_PORT', '15060')}"
TIMEOUT = 5
CLOSE_REASON = "rtp stream error"


@pytest.fixture
async def agent():
    """A registered agent, its incoming calls, and a way to start a runtime
    with another timeout."""
    runtimes = []

    async def start(rtp_timeout: int = TIMEOUT, extra_config_text: str = ""):
        runtime = Runtime()
        runtimes.append(runtime)
        await runtime.start(
            Config(
                net_interface="127.0.0.1",
                max_concurrent_calls=None,
                audio_source="ausine,440",
                rtp_timeout=rtp_timeout,
                sip_trace=True,
                extra_config_text=extra_config_text,
            )
        )
        ua = await UserAgent.create(
            runtime, Account(user="1003", password="bench1234", domain=DOMAIN)
        )
        await ua.register()
        incoming: asyncio.Queue = asyncio.Queue()
        ua.on_incoming(incoming.put_nowait)
        return ua, incoming

    try:
        yield start
    finally:
        await docker("unpause")
        await asyncio.to_thread(fs_cli, "hupall NORMAL_CLEARING")
        for runtime in runtimes:
            await runtime.close()


async def docker(command: str):
    await asyncio.to_thread(
        subprocess.run, ["docker", command, CONTAINER], capture_output=True, check=False
    )


def closed(call) -> asyncio.Future:
    future = asyncio.get_running_loop().create_future()

    def listener(event):
        if event.event is Event.CALL_CLOSED and not future.done():
            future.set_result(event.text)

    call.on(listener)
    return future


async def seconds_until(future, limit: float) -> float | None:
    """How long ``future`` took, or None when it is still pending at ``limit``."""
    start = time.monotonic()
    try:
        await asyncio.wait_for(asyncio.shield(future), limit)
    except TimeoutError:
        return None
    return time.monotonic() - start


async def call_from_switch(incoming, application: str):
    """Have the switch call the agent; the far end is ``application``."""
    channel = str(uuid.uuid4())
    await asyncio.to_thread(
        fs_cli, f"bgapi originate {{origination_uuid={channel}}}user/1003 &{application}"
    )
    call = await asyncio.wait_for(incoming.get(), 10)
    ended = closed(call)
    await call.answer()
    await call.wait_established()
    return call, ended, channel


async def freeze_switch():
    await docker("pause")


async def test_a_far_end_that_goes_dead_closes_the_call(agent):
    ua, _ = await agent()
    call = await ua.dial(f"sip:9196@{DOMAIN}")
    await call.wait_established()
    ended = closed(call)
    await asyncio.sleep(2)

    await freeze_switch()
    took = await seconds_until(ended, TIMEOUT * 3)

    assert took is not None, "the dead call was never closed"
    assert TIMEOUT - 1 <= took <= TIMEOUT + 3
    assert ended.result() == CLOSE_REASON
    assert call.close_cause is CloseCause.TIMEOUT


async def test_the_stacks_own_setting_still_times_a_dead_call(agent):
    # Given as raw configuration, the stack arms the timeout itself.
    ua, _ = await agent(rtp_timeout=0, extra_config_text=f"rtp_timeout {TIMEOUT}\n")
    call = await ua.dial(f"sip:9196@{DOMAIN}")
    await call.wait_established()
    ended = closed(call)
    await asyncio.sleep(2)

    await freeze_switch()
    took = await seconds_until(ended, TIMEOUT * 3)

    assert took is not None, "the dead call was never closed"
    assert call.close_cause is CloseCause.TIMEOUT


async def test_with_no_timeout_a_dead_call_stays_open(agent):
    ua, _ = await agent(rtp_timeout=0)
    call = await ua.dial(f"sip:9196@{DOMAIN}")
    await call.wait_established()
    ended = closed(call)
    await asyncio.sleep(2)

    await freeze_switch()

    assert await seconds_until(ended, TIMEOUT * 2) is None


async def test_a_call_with_audio_outlives_the_timeout(agent):
    ua, _ = await agent()
    call = await ua.dial(f"sip:9196@{DOMAIN}")
    await call.wait_established()

    assert await seconds_until(closed(call), TIMEOUT * 3) is None


async def test_a_call_that_never_receives_audio_is_closed(agent):
    _, incoming = await agent()
    start = time.monotonic()
    _, ended, _ = await call_from_switch(incoming, "park()")

    assert await seconds_until(ended, TIMEOUT * 3) is not None
    assert TIMEOUT - 1 <= time.monotonic() - start <= TIMEOUT + 4
    assert ended.result() == CLOSE_REASON


async def test_the_timeout_bye_says_why(agent):
    _, incoming = await agent()
    with capture_sip_trace() as records:
        call, ended, _ = await call_from_switch(incoming, "park()")
        await call.set_hangup_headers({"X-Queue": "sales"})
        assert await seconds_until(ended, TIMEOUT * 3) is not None
        await asyncio.sleep(0.5)

    byes = [r for r in records if "\nBYE " in r or r.startswith("BYE ")]
    assert byes, "no BYE was sent for the timed-out call"
    assert 'Reason: SIP;cause=408;text="RTP timeout"' in byes[0]
    assert "X-Queue: sales" in byes[0]


async def test_holds_longer_than_the_timeout_do_not_close_the_call(agent):
    # A parked channel sends no audio when the call resumes, only RTCP after a
    # few seconds: the far end that a clock left running across the hold drops.
    _, incoming = await agent()
    call, ended, _ = await call_from_switch(incoming, "park()")

    for _ in range(3):
        await call.hold()
        assert await seconds_until(ended, TIMEOUT + 2) is None, "closed while held"
        await call.resume()
        assert await seconds_until(ended, 2) is None, "closed on resume"


async def test_holds_by_the_far_end_do_not_close_the_call(agent):
    _, incoming = await agent()
    _, ended, channel = await call_from_switch(incoming, "echo()")

    for _ in range(2):
        await asyncio.to_thread(fs_cli, f"uuid_hold {channel}")
        assert await seconds_until(ended, TIMEOUT + 2) is None, "closed while held"
        await asyncio.to_thread(fs_cli, f"uuid_hold off {channel}")
        assert await seconds_until(ended, 2) is None, "closed on resume"


async def test_each_call_follows_its_own_timeout(agent):
    _, incoming = await agent()
    kept, kept_ended, _ = await call_from_switch(incoming, "park()")
    await kept.set_rtp_timeout(0)
    timed, timed_ended, _ = await call_from_switch(incoming, "park()")
    await timed.set_rtp_timeout(2)

    assert await seconds_until(timed_ended, 6) is not None
    assert timed_ended.result() == CLOSE_REASON
    assert await seconds_until(kept_ended, TIMEOUT + 2) is None
