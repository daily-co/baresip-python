#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

# /// script
# requires-python = ">=3.11"
# dependencies = ["baresip-python>=0.8.1"]
# ///

"""Dial out: call the bench's echo test, talk for ten seconds, hang up —
then show what a failed call looks like.

Audio here is a generated tone (ausine) echoed back by the far end — no
code touches PCM. For the programmatic path, where your code reads and
writes the call's audio, see 03_echo_aumem.py.

Defaults match the local FreeSWITCH bench (see bench/README.md):

    SIP_USER=1001 SIP_PASS=bench1234 SIP_DOMAIN=127.0.0.1:15060 uv run examples/02_dial.py

With your own account, name who to call; the busy demonstration is the
bench's alone:

    SIP_USER=alice SIP_PASS=secret SIP_DOMAIN=sip.example.com \\
        SIP_DIAL=sip:bob@sip.example.com uv run examples/02_dial.py
"""

import asyncio
import os
import sys

from baresip import (
    Account,
    CallBusy,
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
    # Tone out, recording in. The stack leaves loopback, where the bench
    # lives, out of its address discovery unless pinned to it.
    await runtime.start(
        Config(
            net_interface="127.0.0.1" if LOCAL else None,
            audio_source="ausine,440",
            audio_player="aufile,/tmp/dial_rx.wav",
        )
    )
    try:
        account = Account(
            user=os.environ.get("SIP_USER", "1001"),
            password=os.environ.get("SIP_PASS", "bench1234"),
            domain=DOMAIN,
            extra_params=NAT,
        )
        ua = await UserAgent.create(runtime, account)
        await register(ua)

        # A good call: on the bench, the echo service answers and reflects
        # our tone.
        # Extra INVITE headers travel with the dial — P-Asserted-Identity
        # is the classic one, asserting who is calling toward a trunk that
        # trusts you (Twilio, carrier SBCs). Any authentication challenge
        # on the INVITE is answered with the account's credentials
        # automatically, like registration.
        call = await ua.dial(
            DIAL,
            headers={"P-Asserted-Identity": f"<sip:{account.user}@{DOMAIN}>"},
        )
        try:
            await call.wait_established()  # raises CallBusy/CallDeclined/... on failure
        except CallFailed as exc:
            sys.exit(f"the call to {DIAL} failed: {exc}")
        print(f"talking to {call.peer} — holding the call for 10 s", flush=True)
        await asyncio.sleep(10)
        await call.hangup()
        print("hung up", flush=True)
        check_audio(call)

        # A failed call: the bench's 9486 always answers busy. Ordinary
        # telephony outcomes arrive as typed exceptions, not error codes.
        if LOCAL:
            try:
                failed = await ua.dial(f"sip:9486@{DOMAIN}")
                await failed.wait_established()
            except CallBusy:
                print("9486 is busy — as expected", flush=True)
            except CallFailed as exc:
                print(f"call failed otherwise: {exc}", flush=True)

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
