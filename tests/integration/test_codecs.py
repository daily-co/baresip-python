#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Codec names as an application writes them (`make bench-up` first)."""

import logging
import os

import pytest

pytest.importorskip("baresip._native")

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
