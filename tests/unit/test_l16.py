#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Uncompressed audio (L16): offered only when an account names it."""

import asyncio
import contextlib

import pytest

pytest.importorskip("baresip._native")

from pcm_helpers import carries

from baresip import BaresipError


@pytest.mark.parametrize(
    ("codec", "rate", "channels"),
    [("L16/48000/1", 48000, 1), ("L16/16000/2", 16000, 2), ("L16/8000/1", 8000, 1)],
)
async def test_a_call_on_l16_carries_audio_both_ways(local_stack, codec, rate, channels):
    agent, own, _ = local_stack
    caller = await agent("a", audio_codecs=(codec,))
    callee = await agent("b", audio_codecs=(codec,))
    incoming: asyncio.Queue = asyncio.Queue()
    callee.on_incoming(incoming.put_nowait)

    placed = await caller.dial(f"sip:b@{own}")
    received = await asyncio.wait_for(incoming.get(), 5)
    await received.answer()
    await placed.wait_established()
    await received.wait_established()
    await asyncio.sleep(0.5)

    info = placed.audio.info()
    assert (info.tx_sample_rate, info.tx_channels) == (rate, channels)
    assert (info.rx_sample_rate, info.rx_channels) == (rate, channels)
    assert await carries(placed, received, 440)
    assert await carries(received, placed, 1000)
    await placed.hangup()


async def test_l16_gives_its_own_packet_time_once_the_call_is_up(local_stack):
    agent, own, invites = local_stack
    caller = await agent("a", audio_codecs=("L16/48000/1",), extra_params=("ptime=20",))
    callee = await agent("b", audio_codecs=("L16/48000/1",))
    incoming: asyncio.Queue = asyncio.Queue()
    callee.on_incoming(incoming.put_nowait)

    placed = await caller.dial(f"sip:b@{own}")
    received = await asyncio.wait_for(incoming.get(), 5)
    await received.answer()
    await received.wait_established()
    assert "a=ptime:20" in invites.sent[0]

    await received.hold()
    async with asyncio.timeout(5):  # the trace arrives on a thread of its own
        while len(invites.sent) < 2:
            await asyncio.sleep(0.01)
    assert "a=ptime:10" in invites.sent[-1]
    await received.resume()
    await asyncio.sleep(0.5)
    assert await carries(received, placed, 440)
    await placed.hangup()


@pytest.mark.parametrize("codecs", [None, ()], ids=["default", "empty"])
async def test_l16_is_not_offered_unless_named(local_stack, codecs):
    agent, own, invites = local_stack
    account = {} if codecs is None else {"audio_codecs": codecs}
    caller = await agent("a", **account)

    call = await caller.dial(f"sip:nobody@{own}")
    await asyncio.sleep(0.5)
    with contextlib.suppress(BaresipError):
        await call.hangup()

    assert invites.sent and "L16" not in invites.sent[0]


async def test_l16_is_offered_when_named(local_stack):
    agent, own, invites = local_stack
    caller = await agent("a", audio_codecs=("L16/48000/1", "pcmu"))

    call = await caller.dial(f"sip:nobody@{own}")
    await asyncio.sleep(0.5)
    with contextlib.suppress(BaresipError):
        await call.hangup()

    assert "L16/48000" in invites.sent[0]
    assert "PCMU/8000" in invites.sent[0]
