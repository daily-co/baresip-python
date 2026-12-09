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
