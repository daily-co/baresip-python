#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The no-audio timeout, between two agents in one runtime.

No switch is involved, so both ends send audio and RTCP the whole time:
these checks cover what must not close a call. What does close one (a far
end that goes silent) needs the bench; see
tests/integration/test_rtp_timeout.py.
"""

import asyncio
import itertools

import pytest

pytest.importorskip("baresip._native")

from baresip import Account, Config, Event, StaleHandleError
from baresip.runtime import Runtime
from baresip.ua import UserAgent

TIMEOUT = 2
_PORTS = itertools.count(15240)


@pytest.fixture
async def pair():
    own = f"127.0.0.1:{next(_PORTS)}"
    runtime = Runtime()
    await runtime.start(
        Config(
            net_interface="127.0.0.1",
            rtp_timeout=TIMEOUT,
            video_size=(320, 240),
            video_fps=15.0,
            extra_config_text=f"sip_listen {own}\n",
        )
    )
    ua_a = await UserAgent.create(
        runtime, Account(user="alice", password="", domain=own, reg_interval=0)
    )
    ua_b = await UserAgent.create(
        runtime, Account(user="bob", password="", domain=own, reg_interval=0)
    )
    incoming: asyncio.Queue = asyncio.Queue()
    ua_b.on_incoming(incoming.put_nowait)

    async def connect(video: bool = False):
        a_call = await ua_a.dial(f"sip:bob@{own}", video=video)
        b_call = await asyncio.wait_for(incoming.get(), 5)
        await b_call.answer(video=video)
        await a_call.wait_established()
        await b_call.wait_established()
        return a_call, b_call

    try:
        yield connect
    finally:
        await runtime.close()


def closed(call) -> asyncio.Future:
    future = asyncio.get_running_loop().create_future()

    def listener(event):
        if event.event is Event.CALL_CLOSED and not future.done():
            future.set_result(event.text)

    call.on(listener)
    return future


async def stays_open(*futures, seconds: float) -> bool:
    done, _ = await asyncio.wait(futures, timeout=seconds)
    return not done


async def test_a_call_with_audio_outlives_the_timeout(pair):
    a_call, b_call = await pair()
    assert await stays_open(closed(a_call), closed(b_call), seconds=TIMEOUT * 3)


async def test_a_video_stream_with_no_picture_does_not_close_the_call(pair):
    # Nobody sends a frame: only the audio stream is timed.
    a_call, b_call = await pair(video=True)
    a_call.video.info()  # video was negotiated
    assert await stays_open(closed(a_call), closed(b_call), seconds=TIMEOUT * 3)


async def test_a_hold_longer_than_the_timeout_does_not_close_the_call(pair):
    a_call, b_call = await pair()
    a_closed, b_closed = closed(a_call), closed(b_call)
    for _ in range(2):
        await a_call.hold()
        assert await stays_open(a_closed, b_closed, seconds=TIMEOUT * 2)
        await a_call.resume()
        assert await stays_open(a_closed, b_closed, seconds=TIMEOUT + 1)


async def test_a_call_takes_a_timeout_of_its_own(pair):
    a_call, b_call = await pair()
    await a_call.set_rtp_timeout(0)
    await b_call.set_rtp_timeout(1)
    assert await stays_open(closed(a_call), closed(b_call), seconds=4)


@pytest.mark.parametrize("seconds", [-1, 1.5, True, "3", 4_294_968])
async def test_set_rtp_timeout_refuses_a_bad_value(pair, seconds):
    a_call, _ = await pair()
    with pytest.raises(ValueError):
        await a_call.set_rtp_timeout(seconds)


async def test_set_rtp_timeout_on_a_closed_call(pair):
    a_call, _ = await pair()
    ended = closed(a_call)
    await a_call.hangup()
    await asyncio.wait_for(ended, 5)
    with pytest.raises(StaleHandleError):
        await a_call.set_rtp_timeout(5)


async def test_the_timeout_is_sent_only_when_it_changes(monkeypatch):
    # The native layer keeps the value from one runtime to the next.
    from baresip._native import lib

    sent: list[str] = []
    real = Runtime.cmd

    async def spy(self, cmd_id, *, args=None, timeout=None):
        if cmd_id == lib.BP_CMD_SET_RTP_TIMEOUT:
            sent.append(args)
        return await real(self, cmd_id, args=args, timeout=timeout)

    monkeypatch.setattr(Runtime, "cmd", spy)
    for rtp_timeout in (7, 7, 0, 0):
        runtime = Runtime()
        await runtime.start(Config(net_interface="127.0.0.1", rtp_timeout=rtp_timeout))
        await runtime.close()

    assert sent == ["7", "0"]
