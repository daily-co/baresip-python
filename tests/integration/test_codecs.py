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

from built_modules import HAS_AMR
from pcm_helpers import carries
from test_telephony_gates import capture_sip_trace, fs_cli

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


@pytest.mark.skipif(not HAS_AMR, reason="this build has no AMR")
@pytest.mark.parametrize(("codec", "rate"), [("amr", 8000), ("amr-wb", 16000)])
@pytest.mark.parametrize("caller", ["us", "the switch"])
async def test_an_amr_call_with_the_switch_carries_audio(codec, rate, caller):
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1", sip_trace=True))
    try:
        ua = await UserAgent.create(
            runtime,
            Account(user="1003", password="bench1234", domain=DOMAIN, audio_codecs=(codec,)),
        )
        incoming: asyncio.Queue = asyncio.Queue()
        ua.on_incoming(incoming.put_nowait)
        await ua.register()
        with capture_sip_trace() as records:
            if caller == "us":
                call = await ua.dial(f"sip:9196@{DOMAIN}")
            else:
                originate = f"originate {{absolute_codec_string={codec.upper()}}}user/1003 &echo()"
                await asyncio.to_thread(fs_cli, f"bgapi {originate}")
                call = await asyncio.wait_for(incoming.get(), 10)
                await call.answer()
            await call.wait_established()

        if (codec, caller) == ("amr", "the switch"):
            # The switch offers its one mode, which the answer repeats.
            offer = next(r for r in records if "INVITE sip:1003" in r and "m=audio" in r)
            answer = next(r for r in records if "SIP/2.0 200" in r and "m=audio" in r)
            assert "mode-set=7" in offer and "mode-set=7" in answer
        await asyncio.sleep(0.5)
        info = call.audio.info()
        assert (info.tx_sample_rate, info.rx_sample_rate) == (rate, rate)
        assert await carries(call, call, 440)
        await call.hangup()
    finally:
        await runtime.close()
