#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

# /// script
# requires-python = ">=3.11"
# dependencies = ["baresip-python>=0.8.1"]
# ///

"""DTMF both ways: a mini-IVR that reacts to keys, and a caller that presses them.

Run without arguments to be the IVR: answer, then press 1 to hear a tone,
press 2 to hang up. Run with a SIP URI to be the caller instead: dial it
and press 1, then 2 — dialing the IVR from a second terminal drives one
with the other.

"Play a file" mid-call simply means writing its PCM through
``call.audio.write()``. Audio drivers are chosen in configuration when
the runtime starts and stay put — there is no mid-call driver
switching. Audio a program decides on at runtime is what the aumem
driver is for: it is just bytes the program writes.

Defaults match the local FreeSWITCH bench (see bench/README.md):

    SIP_USER=1001 SIP_PASS=bench1234 SIP_DOMAIN=127.0.0.1:15060 uv run examples/05_dtmf_ivr.py
    SIP_USER=1002 SIP_PASS=bench1234 uv run examples/05_dtmf_ivr.py sip:1001@127.0.0.1:15060
"""

import asyncio
import math
import os
import struct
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
# aumem audio both ways (the default driver). The stack leaves loopback,
# where the bench lives, out of its address discovery unless pinned to it.
CONF = Config(net_interface="127.0.0.1" if LOCAL else None)


def tone(rate: int, seconds: float = 1.0, freq: int = 660) -> bytes:
    n = int(rate * seconds)
    return b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate))) for i in range(n)
    )


async def serve(ua) -> None:
    """The IVR side: react to the caller's keys until they hang up."""
    incoming: asyncio.Queue = asyncio.Queue()
    ua.on_incoming(incoming.put_nowait)
    print("IVR ready — waiting for a call; press 1 for a tone, 2 to hang up", flush=True)

    call = await incoming.get()
    done = asyncio.get_running_loop().create_future()

    def on_digit(event):
        print(f"caller pressed {event.digit} ({event.duration_ms} ms)", flush=True)
        if event.digit == "1":
            info = call.audio.info()
            call.audio.write(tone(info.tx_sample_rate))
        elif event.digit == "2" and not done.done():
            done.set_result(None)

    def on_event(event):
        if event.event is Event.CALL_CLOSED and not done.done():
            done.set_result(None)

    call.on_dtmf(on_digit)
    call.on(on_event)
    await call.answer()
    await done
    if call.state is not CallState.CLOSED:
        await call.hangup()
    print("call finished", flush=True)
    check_audio(call)


async def press(ua, uri: str) -> None:
    """The caller side: dial the IVR and press its keys."""
    call = await ua.dial(uri)
    try:
        await call.wait_established()
    except CallFailed as exc:
        sys.exit(f"the call to {uri} failed: {exc}")
    print(f"connected to {uri}; pressing 1, then 2", flush=True)
    await call.send_dtmf("1")
    await asyncio.sleep(2)  # long enough to hear the tone come back
    await call.send_dtmf("2")  # asks the IVR to hang up
    await asyncio.sleep(2)
    if call.state is not CallState.CLOSED:
        await call.hangup()
    check_audio(call)


async def main():
    runtime = Runtime()
    await runtime.start(CONF)
    try:
        account = Account(
            user=os.environ.get("SIP_USER", "1001"),
            password=os.environ.get("SIP_PASS", "bench1234"),
            domain=DOMAIN,
            extra_params=NAT,
        )
        ua = await UserAgent.create(runtime, account)
        await register(ua)
        if len(sys.argv) > 1:
            await press(ua, sys.argv[1])
        else:
            await serve(ua)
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
