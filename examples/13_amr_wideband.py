#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

# /// script
# requires-python = ">=3.11"
# dependencies = ["baresip-python>=0.8.4"]
# ///

"""Wideband audio on a phone call: offer AMR-WB, and take what is agreed.

Phone calls are usually G.711: 8 kHz audio, the sound of a telephone.
AMR-WB, which phones and carriers call HD Voice, carries 16 kHz, and some
SIP trunk providers now pass it through. An account offers it when its
``audio_codecs`` names it, and the order is the preference. PCMU stays at
the end for a far end that takes neither AMR codec.

Nothing else needs a setting. The packing (bandwidth-efficient or
octet-aligned) and the bitrates are agreed in the call setup.

The call's sample rate says what was agreed: 16000 is AMR-WB, 8000 is
AMR-NB or PCMU. This example prints it, then echoes the far end's audio.

With no settings it needs no server: a phone in the same process takes the
call and plays a tone.

    uv run examples/13_amr_wideband.py

Through a SIP trunk, name the phone to call. It rings, and whoever answers
hears their own voice:

    SIP_USER=+15551230000 SIP_AUTH_USER=my-login SIP_PASS=secret \\
        SIP_DOMAIN=my-trunk.pstn.twilio.com \\
        SIP_DIAL=sip:+15557654321@my-trunk.pstn.twilio.com \\
        uv run examples/13_amr_wideband.py

SIP_TRACE=1 prints the SIP messages, which show the codecs each side named.
They can carry credentials, so look before you share them.
"""

import asyncio
import logging
import math
import os
import struct
import sys

from baresip import (
    Account,
    AudioNotActive,
    AudioRestarted,
    CallFailed,
    Config,
    Runtime,
    UserAgent,
)

ADDRESS = "127.0.0.1:5793"
DIAL = os.environ.get("SIP_DIAL")
CODECS = ("amr-wb", "amr", "pcmu")


async def main():
    trace = bool(os.environ.get("SIP_TRACE"))
    if trace:
        logging.basicConfig(format="%(message)s")
        logging.getLogger("baresip.native.sip").setLevel(logging.DEBUG)

    runtime = Runtime()
    if DIAL:
        await runtime.start(Config(sip_trace=trace))
    else:
        # Both ends live in this process, on loopback.
        await runtime.start(
            Config(
                net_interface="127.0.0.1",
                sip_trace=trace,
                extra_config_text=f"sip_listen {ADDRESS}\n",
            )
        )
    try:
        if DIAL:
            account = Account(
                user=os.environ["SIP_USER"],
                password=os.environ["SIP_PASS"],
                domain=os.environ["SIP_DOMAIN"],
                auth_user=os.environ.get("SIP_AUTH_USER"),
                reg_interval=0,  # a trunk takes calls without registration
                audio_codecs=CODECS,
                # Behind a home or office router, STUN finds the public
                # address the far end has to send audio to.
                extra_params=("medianat=stun", "stunserver=stun:stun.l.google.com:19302"),
            )
        else:
            await start_phone(runtime)
            account = Account(
                user="bot", password="", domain=ADDRESS, reg_interval=0, audio_codecs=CODECS
            )

        bot = await UserAgent.create(runtime, account)
        target = DIAL or f"sip:phone@{ADDRESS}"
        call = await bot.dial(target)
        try:
            await call.wait_established()
        except CallFailed as exc:
            sys.exit(f"the call to {target} failed: {exc}")

        rate = call.audio.info().tx_sample_rate
        kind = "wideband, AMR-WB" if rate == 16000 else "narrowband, AMR-NB or PCMU"
        print(f"audio: {rate} Hz ({kind})", flush=True)

        echoed = await echo(call, seconds=20 if DIAL else 2)
        print(f"echoed {echoed / (2 * rate):.1f} s of the far end's audio", flush=True)
        await call.hangup()
    finally:
        await runtime.close()


async def echo(call, seconds: float) -> int:
    """Send the far end's audio back for ``seconds``; returns the bytes echoed."""
    echoed = 0
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while loop.time() < deadline:
        try:
            pcm = call.audio.read(4096)
            if pcm:
                echoed += call.audio.write(pcm)
        except AudioRestarted:
            continue  # the audio was renegotiated, or is about to end
        except AudioNotActive:
            break  # the far end hung up
        await asyncio.sleep(0.01)
    return echoed


async def start_phone(runtime) -> None:
    """The far end when there is no server: answers and plays a tone."""
    phone = await UserAgent.create(
        runtime,
        Account(user="phone", password="", domain=ADDRESS, reg_interval=0, audio_codecs=CODECS),
    )

    async def take(call):
        await call.answer()
        await call.wait_established()
        rate = call.audio.info().tx_sample_rate
        call.audio.write(
            b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
                for i in range(rate)
            )
        )

    phone.on_incoming(lambda call: asyncio.ensure_future(take(call)))


if __name__ == "__main__":
    asyncio.run(main())
