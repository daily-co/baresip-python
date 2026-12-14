#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

# /// script
# requires-python = ">=3.11"
# dependencies = ["baresip-python>=0.8.1"]
# ///

"""Programmatic PCM: your code reads and writes the call's audio.

The aumem driver (the default) gives each call a pair of buffers:
read() returns what the far end is saying, write() queues what to say —
plain bytes of 16-bit PCM, no sound card, no files. This is the shape a
voice agent needs: the stack does SIP, RTP, and codecs; your code just
handles samples.

Defaults match the local FreeSWITCH bench (see bench/README.md):

    SIP_USER=1001 SIP_PASS=bench1234 SIP_DOMAIN=127.0.0.1:15060 uv run examples/03_echo_aumem.py

With your own account, SIP_DIAL names who to call; they hear a tone, then
themselves.
"""

import asyncio
import math
import os
import struct
import sys

from baresip import (
    Account,
    AudioNotActive,
    CallFailed,
    Config,
    RegistrationError,
    Runtime,
    UserAgent,
)

DOMAIN = os.environ.get("SIP_DOMAIN", "127.0.0.1:15060")
# The local FreeSWITCH test switch (bench/README.md) answers on loopback.
LOCAL = DOMAIN.startswith(("127.", "localhost"))
# Behind a home or office router, STUN finds the public address the far
# end has to send audio to. The test switch is on this machine and needs none.
NAT = () if LOCAL else ("medianat=stun", "stunserver=stun:stun.l.google.com:19302")
# Who to call: the bench's echo service unless SIP_DIAL names someone.
DIAL = os.environ.get("SIP_DIAL") or (f"sip:9196@{DOMAIN}" if LOCAL else None)


async def main():
    if DIAL is None:
        sys.exit(
            "set SIP_DIAL to the address to call, for example SIP_DIAL=sip:bob@sip.example.com"
        )
    runtime = Runtime()
    # aumem both ways (the default driver). The stack leaves loopback, where
    # the bench lives, out of its address discovery unless pinned to it.
    await runtime.start(Config(net_interface="127.0.0.1" if LOCAL else None))
    try:
        account = Account(
            user=os.environ.get("SIP_USER", "1001"),
            password=os.environ.get("SIP_PASS", "bench1234"),
            domain=DOMAIN,
            extra_params=NAT,
        )
        ua = await UserAgent.create(runtime, account)
        await register(ua)

        call = await ua.dial(DIAL)
        try:
            await call.wait_established()
        except CallFailed as exc:
            sys.exit(f"the call to {DIAL} failed: {exc}")

        info = call.audio.info()
        print(f"audio up: {info.tx_sample_rate} Hz, {info.tx_channels} ch", flush=True)

        # Say something: one second of a 440 Hz tone, generated as PCM.
        rate = info.tx_sample_rate
        tone = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(rate)
        )
        call.audio.write(tone)

        # Then echo: whatever the far end sends goes straight back. The
        # bench's 9196 is itself an echo service, so the tone keeps bouncing between
        # us — your speakers are not involved, only your code is.
        echoed = 0
        deadline = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < deadline:
            try:
                pcm = call.audio.read(4096)
            except AudioNotActive:
                break  # the far end hung up under us
            if pcm:
                echoed += call.audio.write(pcm)
            else:
                await asyncio.sleep(0.01)
        print(f"echoed {echoed} bytes of the far end's audio back at it", flush=True)

        await call.hangup()
        check_audio(call)
        await ua.unregister()
    finally:
        await runtime.close()


# When something goes wrong, say what to check instead of printing a traceback.


async def register(ua) -> None:
    """Register, or exit saying what to check."""
    try:
        await ua.register()
    except RegistrationError as exc:
        if exc.status in (401, 403, 407):
            hint = "check SIP_USER and SIP_PASS"
        elif LOCAL:
            hint = "is the test switch running? `make bench-up` in the repository starts it"
        else:
            hint = "check SIP_DOMAIN, and that this machine can reach it"
        sys.exit(f"could not register with {DOMAIN} ({exc}): {hint}")


def check_audio(call) -> None:
    """Say so when none of the far end's audio arrived: usually NAT."""
    stats = call.final_stats
    if stats is not None and stats.rx_packets == 0:
        print(
            "no audio arrived from the far end; behind a router that is usually NAT, see "
            "https://daily-co.github.io/baresip-python/get-started/#no-audio-arrived-from-the-far-end",
            flush=True,
        )


if __name__ == "__main__":
    asyncio.run(main())
