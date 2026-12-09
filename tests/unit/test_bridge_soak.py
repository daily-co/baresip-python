#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""A long bridged call: nothing dropped, no delay building up, memory flat.

Ten minutes, so it runs only when asked for:

    pytest -m soak tests/unit/test_bridge_soak.py
"""

import asyncio
import contextlib
import os
import subprocess
import time

import pytest

pytest.importorskip("baresip._native")

from pcm_helpers import heard, tone

from baresip import BaresipError

pytestmark = pytest.mark.soak

SOAK_SECONDS = int(os.environ.get("BRIDGE_SOAK_SECONDS", "600"))
SETTLE_SECONDS = min(120, SOAK_SECONDS // 4)
RSS_GROWTH_LIMIT = 1.05


def rss_kb() -> int:
    out = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True, check=True
    )
    return int(out.stdout.strip())


async def talk(call, freq: float, stop: asyncio.Event) -> None:
    """Send a tone into ``call`` until ``stop`` is set."""
    info = call.audio.info()
    rate, channels, frame = info.tx_sample_rate, info.tx_channels, info.tx_sample_rate // 50
    position, tick = 0, time.monotonic()
    while not stop.is_set():
        with contextlib.suppress(BaresipError):
            call.audio.write(tone(freq, rate, channels, frame, position))
        position += frame
        tick += 0.02
        await asyncio.sleep(max(0.0, tick - time.monotonic()))


async def test_a_long_bridge_drops_nothing_and_holds_its_memory(local_stack):
    agent, own, _ = local_stack
    everything = ("opus/48000/2", "g722/16000/1", "pcmu", "pcma")
    caller = await agent("c", audio_codecs=("opus/48000/2",))
    bot = await agent("b", audio_codecs=everything)
    target = await agent("t", audio_codecs=("pcmu",))
    at_bot, at_target = asyncio.Queue(), asyncio.Queue()
    bot.on_incoming(at_bot.put_nowait)
    target.on_incoming(at_target.put_nowait)
    caller_call = await caller.dial(f"sip:b@{own}")
    first = await asyncio.wait_for(at_bot.get(), 5)
    await first.answer()
    await caller_call.wait_established()
    second = await bot.dial(f"sip:t@{own}")
    target_call = await asyncio.wait_for(at_target.get(), 5)
    await target_call.answer()
    await second.wait_established()
    await asyncio.sleep(0.5)

    await first.bridge(second)
    stop = asyncio.Event()
    talkers = [
        asyncio.create_task(talk(caller_call, 440, stop)),
        asyncio.create_task(talk(target_call, 1000, stop)),
    ]
    try:
        await asyncio.sleep(SETTLE_SECONDS)
        settled = rss_kb()
        deepest = 0
        end = time.monotonic() + SOAK_SECONDS - SETTLE_SECONDS
        while time.monotonic() < end:
            await asyncio.sleep(5)
            # Drain the far ends, as an application that listens would.
            for call in (caller_call, target_call):
                with contextlib.suppress(BaresipError):
                    call.audio.read(1 << 20)
            for call in (first, second):
                deepest = max(deepest, call.audio.stats().tx_buffered)
        grown = rss_kb()
    finally:
        stop.set()
        await asyncio.gather(*talkers)

    expected = (SOAK_SECONDS - 5) * 50
    for call in (first, second):
        stats = call.audio.stats()
        assert stats.bridge_dropped_frames == 0
        assert stats.bridge_frames > expected * 0.98
    # The ring between the calls never held more than the bridge's cap.
    cap = max(c.audio.info().tx_sample_rate * c.audio.info().tx_channels for c in (first, second))
    assert deepest <= cap * 2 * 120 // 1000 + 4096
    assert grown <= settled * RSS_GROWTH_LIMIT, f"RSS grew {settled} -> {grown} KiB"
    _, share = await heard(caller_call, target_call, 440)
    assert share > 0.8, "the bridge no longer carries audio"
