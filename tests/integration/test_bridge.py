#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Two calls bridged, with the switch in both of them (`make bench-up` first).

A caller reaches the bot through the switch; the bot calls the switch's echo
service and bridges the two calls. The caller then hears its own voice come
back: through the switch to the bot, across the bridge, to the echo service
and the whole way back.

    pytest -m bench tests/integration/test_bridge.py
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("baresip._native")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "unit"))

from pcm_helpers import heard
from test_telephony_gates import fs_cli

from baresip import Account, CallState, Config, Event
from baresip.runtime import Runtime
from baresip.ua import UserAgent

pytestmark = pytest.mark.bench

DOMAIN = f"127.0.0.1:{os.environ.get('BENCH_SIP_PORT', '15060')}"


@pytest.mark.parametrize("caller_codec", ["pcmu", "g722/16000/1"])
async def test_a_caller_hears_the_echo_through_a_bridge(caller_codec):
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1", max_concurrent_calls=None))
    try:
        bot = await UserAgent.create(
            runtime,
            Account(
                user="1003",
                password="bench1234",
                domain=DOMAIN,
                audio_codecs=("pcmu", "pcma", "g722"),
            ),
        )
        caller = await UserAgent.create(
            runtime,
            Account(user="1004", password="bench1234", domain=DOMAIN, audio_codecs=(caller_codec,)),
        )
        await bot.register()
        await caller.register()
        at_bot: asyncio.Queue = asyncio.Queue()
        bot.on_incoming(at_bot.put_nowait)

        caller_call = await caller.dial(f"sip:1003@{DOMAIN}")
        first = await asyncio.wait_for(at_bot.get(), 10)
        await first.answer()
        await caller_call.wait_established()
        await first.wait_established()
        second = await bot.dial(f"sip:9196@{DOMAIN}")
        await second.wait_established()
        await asyncio.sleep(1.0)
        level, _ = await heard(caller_call, caller_call, 440)
        assert level < 200, "the caller heard an echo before the bridge"

        await first.bridge(second)

        _, share = await heard(caller_call, caller_call, 440, seconds=2.0)
        assert share > 0.8
        for call in (first, second):
            stats = call.audio.stats()
            assert stats.bridge_frames > 50
            assert stats.bridge_dropped_frames == 0

        # The echo service hangs up: the bridge ends and the first call stays.
        ended = asyncio.get_running_loop().create_future()
        second.on(
            lambda e: e.event is Event.CALL_CLOSED and not ended.done() and ended.set_result(0)
        )
        channels = await asyncio.to_thread(fs_cli, "show channels")
        for line in channels.splitlines():
            if "9196" in line and "/1003@" in line:
                await asyncio.to_thread(fs_cli, f"uuid_kill {line.split(',')[0]}")
        await asyncio.wait_for(ended, 5)
        assert first.bridged_with is None
        assert first.state is CallState.ESTABLISHED
    finally:
        await asyncio.to_thread(fs_cli, "hupall NORMAL_CLEARING")
        await runtime.close()


async def test_a_bridge_survives_a_change_of_codec_on_one_call():
    # The switch renegotiates the bot's call to its echo service from PCMU
    # to G.722: the call's streams are replaced under the bridge, at another
    # sample rate, and the bridge converts to the new one from then on.
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1", max_concurrent_calls=None))
    try:
        bot = await UserAgent.create(
            runtime,
            Account(
                user="1003",
                password="bench1234",
                domain=DOMAIN,
                audio_codecs=("pcmu", "g722"),
            ),
        )
        caller = await UserAgent.create(
            runtime,
            Account(user="1004", password="bench1234", domain=DOMAIN, audio_codecs=("pcmu",)),
        )
        await bot.register()
        await caller.register()
        at_bot: asyncio.Queue = asyncio.Queue()
        bot.on_incoming(at_bot.put_nowait)
        caller_call = await caller.dial(f"sip:1003@{DOMAIN}")
        first = await asyncio.wait_for(at_bot.get(), 10)
        await first.answer()
        await caller_call.wait_established()
        await first.wait_established()
        second = await bot.dial(f"sip:9196@{DOMAIN}")
        await second.wait_established()
        await asyncio.sleep(1.0)
        await first.bridge(second)
        _, share = await heard(caller_call, caller_call, 440, seconds=1.5)
        assert share > 0.8
        before = second.audio.info().rx_sample_rate
        other = "G722" if before == 8000 else "PCMU"

        channels = await asyncio.to_thread(fs_cli, "show channels")
        echo = [
            line.split(",")[0]
            for line in channels.splitlines()
            if "9196" in line and "/1003@" in line
        ]
        assert len(echo) == 1
        result = await asyncio.to_thread(fs_cli, f"uuid_media_reneg {echo[0]} ={other}")
        assert "+OK" in result
        await asyncio.sleep(2.0)

        assert second.audio.info().rx_sample_rate != before, "the codec did not change"
        assert first.bridged_with is second
        _, share = await heard(caller_call, caller_call, 440, seconds=1.5)
        assert share > 0.8, "the bridge does not carry audio at the new rate"
    finally:
        await asyncio.to_thread(fs_cli, "hupall NORMAL_CLEARING")
        await runtime.close()


SOAK_SECONDS = int(os.environ.get("BRIDGE_SOAK_SECONDS", "600"))


@pytest.mark.soak
async def test_a_long_bridge_through_the_switch_keeps_carrying_audio():
    """Ten minutes by default; ``BRIDGE_SOAK_SECONDS`` sets another length.

    pytest -m "bench and soak" tests/integration/test_bridge.py
    """
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1", max_concurrent_calls=None))
    try:
        # The switch's echo service answers in the caller's codec, so the bot
        # offers it PCMU alone, and takes G.722 from the caller on a second
        # agent of the same account: the bridge converts for the whole run.
        bot = await UserAgent.create(
            runtime,
            Account(user="1003", password="bench1234", domain=DOMAIN, audio_codecs=("pcmu",)),
        )
        bot_in = await UserAgent.create(
            runtime,
            Account(
                user="1003",
                password="bench1234",
                domain=DOMAIN,
                audio_codecs=("g722/16000/1",),
            ),
        )
        caller = await UserAgent.create(
            runtime,
            Account(
                user="1004",
                password="bench1234",
                domain=DOMAIN,
                audio_codecs=("g722/16000/1",),
            ),
        )
        await bot_in.register()
        await caller.register()
        at_bot: asyncio.Queue = asyncio.Queue()
        bot_in.on_incoming(at_bot.put_nowait)

        caller_call = await caller.dial(f"sip:1003@{DOMAIN}")
        first = await asyncio.wait_for(at_bot.get(), 10)
        await first.answer()
        await caller_call.wait_established()
        await first.wait_established()
        second = await bot.dial(f"sip:9196@{DOMAIN}")
        await second.wait_established()
        await asyncio.sleep(1.0)
        assert first.audio.info().rx_sample_rate != second.audio.info().tx_sample_rate
        await first.bridge(second)

        shares = []
        end = asyncio.get_running_loop().time() + SOAK_SECONDS
        while asyncio.get_running_loop().time() < end:
            _, share = await heard(caller_call, caller_call, 440, seconds=10.0)
            shares.append(share)
            assert first.bridged_with is second, "the bridge ended during the run"

        dropped = [c.audio.stats().bridge_dropped_frames for c in (first, second)]
        carried = [c.audio.stats().bridge_frames for c in (first, second)]
        # A stretch may be marred by a lost packet; nearly all must be clean.
        clean = sum(1 for share in shares if share > 0.8)
        assert clean >= len(shares) * 0.95, f"{len(shares) - clean} of {len(shares)} stretches"
        assert min(carried) > SOAK_SECONDS * 50 * 0.95
        # The switch's audio clock and this machine's differ: its echo
        # returns about 0.2% less audio than was sent (measured: 239.52 s in
        # 239.98 s). The two sides of the bridge therefore slip by a frame
        # every ten seconds or so, on this bench; one hour dropped 276
        # frames of 180,000 one way and 6 the other.
        assert max(dropped) <= max(carried) * 0.005, f"dropped {dropped} of {carried}"
        gaps = [c.audio.stats().bridge_gap_frames for c in (first, second)]
        assert max(gaps) <= max(carried) * 0.005, f"gaps {gaps} of {carried}"
    finally:
        await asyncio.to_thread(fs_cli, "hupall NORMAL_CLEARING")
        await runtime.close()
