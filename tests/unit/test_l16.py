#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Uncompressed audio (L16): offered only when an account names it."""

import asyncio
import contextlib
import itertools
import logging

import pytest

pytest.importorskip("baresip._native")

from pcm_helpers import heard

from baresip import Account, BaresipError, Config
from baresip.runtime import Runtime
from baresip.ua import UserAgent

_PORTS = itertools.count(15320)


class Invites(logging.Handler):
    """The INVITEs the stack sent, as its SIP trace logged them."""

    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.sent: list[str] = []

    def emit(self, record):
        message = record.getMessage()
        if "INVITE sip:" in message and "m=audio" in message:
            self.sent.append(message)


@pytest.fixture
async def stack():
    """A runtime on a known port, an account factory, and its INVITEs."""
    own = f"127.0.0.1:{next(_PORTS)}"
    invites = Invites()
    logger = logging.getLogger("baresip")
    level = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(invites)
    runtime = Runtime()
    await runtime.start(
        Config(
            net_interface="127.0.0.1",
            max_concurrent_calls=None,
            sip_trace=True,
            extra_config_text=f"sip_listen {own}\n",
        )
    )

    async def agent(user: str, **account):
        return await UserAgent.create(
            runtime, Account(user=user, password="", domain=own, reg_interval=0, **account)
        )

    try:
        yield agent, own, invites
    finally:
        await runtime.close()
        logger.removeHandler(invites)
        logger.setLevel(level)


@pytest.mark.parametrize(
    ("codec", "rate", "channels"),
    [("L16/48000/1", 48000, 1), ("L16/16000/2", 16000, 2), ("L16/8000/1", 8000, 1)],
)
async def test_a_call_on_l16_carries_audio_both_ways(stack, codec, rate, channels):
    agent, own, _ = stack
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
async def test_l16_is_not_offered_unless_named(stack, codecs):
    agent, own, invites = stack
    account = {} if codecs is None else {"audio_codecs": codecs}
    caller = await agent("a", **account)

    call = await caller.dial(f"sip:nobody@{own}")
    await asyncio.sleep(0.5)
    with contextlib.suppress(BaresipError):
        await call.hangup()

    assert invites.sent and "L16" not in invites.sent[0]


async def test_l16_is_offered_when_named(stack):
    agent, own, invites = stack
    caller = await agent("a", audio_codecs=("L16/48000/1", "pcmu"))

    call = await caller.dial(f"sip:nobody@{own}")
    await asyncio.sleep(0.5)
    with contextlib.suppress(BaresipError):
        await call.hangup()

    assert "L16/48000" in invites.sent[0]
    assert "PCMU/8000" in invites.sent[0]
