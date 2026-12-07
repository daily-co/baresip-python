#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""A far end's hang-up still arrives after a quiet stretch (`make bench-up` first).

The bench's switch runs in a container, and the path back to this side
through its port forwarding is dropped after 22 to 30 seconds without
traffic, as a NAT's is. Without a keepalive the switch's BYE is lost.

    pytest -m bench tests/integration/test_keepalive.py
"""

import asyncio
import os
import time

import pytest

pytest.importorskip("baresip._native")

from test_telephony_gates import fs_cli

from baresip import Account, CloseCause, Config, Event
from baresip.runtime import Runtime
from baresip.ua import UserAgent

pytestmark = pytest.mark.bench

DOMAIN = f"127.0.0.1:{os.environ.get('BENCH_SIP_PORT', '15060')}"
QUIET = 45


async def hangup_from_the_switch(user: str) -> int:
    channels = await asyncio.to_thread(fs_cli, "show channels")
    mine = [
        line.split(",")[0]
        for line in channels.splitlines()
        if f"/{user}@" in line and "9196" in line
    ]
    for channel in mine:
        await asyncio.to_thread(fs_cli, f"uuid_kill {channel}")
    return len(mine)


@pytest.mark.parametrize("reg_interval", [600, 0], ids=["registered", "unregistered"])
async def test_a_hang_up_arrives_on_udp_after_a_quiet_stretch(reg_interval):
    runtime = Runtime()
    await runtime.start(
        Config(net_interface="127.0.0.1", max_concurrent_calls=None, audio_source="ausine,440")
    )
    try:
        ua = await UserAgent.create(
            runtime,
            Account(user="1003", password="bench1234", domain=DOMAIN, reg_interval=reg_interval),
        )
        if reg_interval:
            await ua.register()
        call = await ua.dial(f"sip:9196@{DOMAIN}")
        await call.wait_established()
        ended = asyncio.get_running_loop().create_future()
        call.on(lambda e: e.event is Event.CALL_CLOSED and not ended.done() and ended.set_result(0))

        deadline = time.monotonic() + QUIET
        while time.monotonic() < deadline:
            assert not ended.done(), "the call closed during the quiet stretch"
            await asyncio.sleep(0.5)

        assert await hangup_from_the_switch("1003") == 1, "the switch had dropped the call"
        await asyncio.wait_for(ended, 5)
        assert call.close_cause is CloseCause.REMOTE_HANGUP
    finally:
        await asyncio.to_thread(fs_cli, "hupall NORMAL_CLEARING")
        await runtime.close()
