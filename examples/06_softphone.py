#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

# /// script
# requires-python = ">=3.11"
# dependencies = ["baresip-python>=0.8.1"]
# ///

"""A real softphone: your speakers and microphone on a SIP call.

The platform's hardware audio driver is picked automatically — coreaudio
on macOS, alsa on Linux. Use a headset: there is no echo cancellation, so
open speakers feed the far end back to itself.

Register and wait for a call (the first one is answered automatically):

    SIP_USER=1001 SIP_PASS=bench1234 SIP_DOMAIN=127.0.0.1:15060 uv run examples/06_softphone.py

Or dial out instead by naming a target:

    SIP_DIAL=sip:9196@127.0.0.1:15060 uv run examples/06_softphone.py

While the call is up, type on stdin:

    digits / * / #  + Enter   send DTMF
    h (or q)        + Enter   hang up and exit

Defaults match the local FreeSWITCH bench (see bench/README.md); its
extension 9196 is an echo service — you should hear yourself back.
"""

import asyncio
import os
import platform
import sys

from baresip import (
    Account,
    CallFailed,
    CallState,
    Config,
    Event,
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
DRIVER = "coreaudio" if platform.system() == "Darwin" else "alsa"
# A Linux server or container usually has no sound card, which this example needs.
NO_SOUND_CARD = DRIVER == "alsa" and not os.path.exists("/dev/snd")
SOUND_CARD_HINT = (
    "this machine has no sound card (/dev/snd is missing), and this example plays the call"
    " on one; examples 03 and 04 need none"
)


async def main():
    runtime = Runtime()
    conf = Config(
        # The hardware driver both ways: what the far end says plays on
        # your speakers, and your microphone is what they hear.
        audio_driver=DRIVER,
        # The bench lives on loopback, which the stack's interface
        # discovery skips unless pinned. Real SIP domains need no pin.
        net_interface="127.0.0.1" if LOCAL else None,
    )
    await runtime.start(conf)
    try:
        account = Account(
            user=os.environ.get("SIP_USER", "1001"),
            password=os.environ.get("SIP_PASS", "bench1234"),
            domain=DOMAIN,
            extra_params=NAT,
        )
        ua = await UserAgent.create(runtime, account)
        await register(ua)

        target = os.environ.get("SIP_DIAL")
        if target:
            print(f"dialing {target} ...", flush=True)
            call = await ua.dial(target)
            try:
                await call.wait_established()
            except CallFailed as exc:
                hint = f"; {SOUND_CARD_HINT}" if NO_SOUND_CARD else ""
                sys.exit(f"the call to {target} failed: {exc}{hint}")
        else:
            incoming: asyncio.Queue = asyncio.Queue()
            ua.on_incoming(incoming.put_nowait)
            print(
                f"registered as {account.user}@{account.domain}; waiting for a call"
                " — set SIP_DIAL=<uri> to dial out instead",
                flush=True,
            )
            call = await incoming.get()
            print(f"call from {call.peer} — answering", flush=True)
            await call.answer()

        def on_digit(event):
            print(f"\n<< received DTMF {event.digit}", flush=True)

        def on_event(event):
            if event.event is Event.CALL_CLOSED:
                print("\ncall ended — press Enter to exit", flush=True)

        call.on_dtmf(on_digit)
        call.on(on_event)

        print(f"call is up ({DRIVER}) — digits + Enter send DTMF, h + Enter hangs up", flush=True)
        while call.state is not CallState.CLOSED:
            # input() runs in a thread so the event loop — and with it the
            # call — keeps running while we wait at the prompt.
            line = (await asyncio.to_thread(input, "> ")).strip()
            if call.state is CallState.CLOSED:
                break
            if line in ("h", "q"):
                await call.hangup()
                break
            for digit in line:
                if digit in "0123456789*#":
                    await call.send_dtmf(digit)

        check_audio(call)
        await ua.unregister()
        print("bye", flush=True)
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
    if stats is not None and stats.rx_packets == 0 and NO_SOUND_CARD:
        print(f"no audio arrived: {SOUND_CARD_HINT}", flush=True)
    elif stats is not None and stats.rx_packets == 0:
        print(
            "no audio arrived from the far end; behind a router that is usually NAT, see "
            "https://daily-co.github.io/baresip-python/get-started/#no-audio-arrived-from-the-far-end",
            flush=True,
        )


if __name__ == "__main__":
    asyncio.run(main())
