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

from pcm_helpers import heard, short_frames_keep_pace

from baresip import BaresipError


@pytest.mark.parametrize(
    ("codec", "rate", "channels"),
    [
        # L16 at 48 kHz mono has 10 ms frames.
        pytest.param("L16/48000/1", 48000, 1, marks=short_frames_keep_pace),
        ("L16/16000/2", 16000, 2),
        ("L16/8000/1", 8000, 1),
    ],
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
    _, share = await heard(placed, received, 440)
    assert share > 0.8
    _, share = await heard(received, placed, 1000)
    assert share > 0.8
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
