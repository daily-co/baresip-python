#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Codec names as an application writes them (`make bench-up` first)."""

import asyncio
import logging
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("baresip._native")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "unit"))

from pcm_helpers import carries
from test_telephony_gates import capture_sip_trace

from baresip import Account, Config
from baresip.runtime import Runtime
from baresip.ua import UserAgent

pytestmark = pytest.mark.bench

DOMAIN = f"127.0.0.1:{os.environ.get('BENCH_SIP_PORT', '15060')}"


async def test_a_bare_opus_is_offered(caplog):
    caplog.set_level(logging.WARNING, logger="baresip")
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1", sip_trace=True))
    try:
        ua = await UserAgent.create(
            runtime,
            Account(
                user="1003", password="bench1234", domain=DOMAIN, audio_codecs=("opus", "pcmu")
            ),
        )
        await ua.register()
        with capture_sip_trace() as records:
            call = await ua.dial(f"sip:9196@{DOMAIN}")
            await call.wait_established()

        # The bench's switch has no Opus and takes PCMU; what is checked is
        # that Opus was found and offered, where a bare name used to be dropped.
        offers = [r for r in records if "INVITE sip:9196" in r and "m=audio" in r]
        assert offers and "opus/48000/2" in offers[-1]
        assert "codec not found" not in caplog.text
        await call.hangup()
    finally:
        await runtime.close()


@pytest.mark.parametrize("rate", [8000, 16000, 48000])
async def test_an_l16_call_to_the_switch_carries_audio(rate):
    # The switch's echo service returns what it hears, uncompressed both ways.
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1"))
    try:
        ua = await UserAgent.create(
            runtime,
            Account(
                user="1003",
                password="bench1234",
                domain=DOMAIN,
                audio_codecs=(f"L16/{rate}/1",),
            ),
        )
        await ua.register()
        call = await ua.dial(f"sip:9196@{DOMAIN}")
        await call.wait_established()
        await asyncio.sleep(0.5)

        info = call.audio.info()
        assert (info.tx_sample_rate, info.rx_sample_rate) == (rate, rate)
        assert await carries(call, call, 440)
        await call.hangup()
    finally:
        await runtime.close()
