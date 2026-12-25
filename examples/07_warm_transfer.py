#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

# /// script
# requires-python = ">=3.11"
# dependencies = ["baresip-python>=0.8.1"]
# ///

"""Warm transfer: consult, bridge the calls yourself, then splice them.

The receptionist pattern, in its two halves:

1. **Bridge-and-listen** — pure audio plumbing, no SIP: the bot pumps
   PCM between its two calls with ``call.audio``, so both parties talk
   through it while it stays in the path (a real bot could record,
   listen, or speak here).
2. **Splice-and-exit** — after ``BRIDGE_SECONDS`` the bot connects the
   parties directly with an attended transfer (a REFER carrying a
   Replaces header) and drops out; both of its legs end, including when
   the target takes the transfer as a new call (``attended_transfer``
   then hangs up the consultation call itself).

The pump in step 1 keeps the bot's code in the audio path. When the bot
only needs to connect the two parties and stay out of the conversation,
``call.bridge(other)`` does it inside the native layer, and also works
when a far end cannot take a transfer request; example 12 shows that.

The bot registers, answers the first caller, and consults
``TRANSFER_TO``. The caller must reach the bot *bridged through the
switch* (dialing its extension) — a switch refuses to transfer a leg
that is not part of a bridge. With the local FreeSWITCH bench (see
bench/README.md), run the bot and then call it with the softphone
example from a second terminal:

    SIP_USER=1001 SIP_PASS=bench1234 SIP_DOMAIN=127.0.0.1:15060 \\
    TRANSFER_TO=sip:9196@127.0.0.1:15060 uv run examples/07_warm_transfer.py

    SIP_USER=1002 SIP_DIAL=sip:1001@127.0.0.1:15060 uv run examples/06_softphone.py

With your own account, TRANSFER_TO names who the caller is handed to.
"""

import asyncio
import os
import sys

from baresip import (
    Account,
    AudioNotActive,
    AudioRestarted,
    CallFailed,
    CallState,
    Config,
    RegistrationError,
    Runtime,
    TransferFailed,
    UserAgent,
)

DOMAIN = os.environ.get("SIP_DOMAIN", "127.0.0.1:15060")
# The local FreeSWITCH test switch (bench/README.md) answers on loopback.
LOCAL = DOMAIN.startswith(("127.", "localhost"))
# Behind a home or office router, STUN finds the public address the far
# end has to send audio to. The test switch is on this machine and needs none.
NAT = () if LOCAL else ("medianat=stun", "stunserver=stun:stun.l.google.com:19302")
# Who the caller is handed to: the bench's echo service unless TRANSFER_TO
# names someone.
TRANSFER_TO = os.environ.get("TRANSFER_TO") or (f"sip:9196@{DOMAIN}" if LOCAL else None)
BRIDGE_SECONDS = float(os.environ.get("BRIDGE_SECONDS", "8"))
# aumem audio both ways (the default driver). The stack leaves loopback,
# where the bench lives, out of its address discovery unless pinned to it.
CONF = Config(net_interface="127.0.0.1" if LOCAL else None)


async def pump(src, dst) -> None:
    # One direction of the bridge: what src's peer says, dst's peer
    # hears. Every 20 ms it moves whatever audio has arrived; the call's
    # buffers absorb the uneven timing. A hold or a renegotiation swaps
    # the streams underneath — the typed audio errors just mean "try
    # again", and the pump carries on until it is cancelled.
    while True:
        try:
            pcm = src.audio.read(3840)
            if pcm:
                dst.audio.write(pcm)
        except (AudioNotActive, AudioRestarted):
            pass
        await asyncio.sleep(0.02)


async def main():
    if TRANSFER_TO is None:
        sys.exit(
            "set TRANSFER_TO to the address to hand the caller to, for example sip:desk@sip.example.com"
        )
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

        incoming: asyncio.Queue = asyncio.Queue()
        ua.on_incoming(incoming.put_nowait)
        print(f"registered as {account.user}@{account.domain}; waiting for a caller", flush=True)
        caller = await incoming.get()
        print(f"call from {caller.peer} — answering", flush=True)
        await caller.answer()
        await caller.wait_established()

        print(f"consulting {TRANSFER_TO} ...", flush=True)
        consult = await ua.dial(TRANSFER_TO)
        try:
            await consult.wait_established()
        except CallFailed as exc:
            await caller.hangup()
            sys.exit(f"the call to {TRANSFER_TO} failed: {exc}")

        # Strategy 1: bridge-and-listen. The bot is the wire between
        # its two calls for a while.
        print(f"bridging the calls for {BRIDGE_SECONDS:g} s", flush=True)
        bridge = [
            asyncio.create_task(pump(caller, consult)),
            asyncio.create_task(pump(consult, caller)),
        ]
        await asyncio.sleep(BRIDGE_SECONDS)
        for task in bridge:
            task.cancel()

        # Strategy 2: splice-and-exit. On success both of the bot's
        # legs end — the parties now talk directly.
        if caller.state is CallState.CLOSED:
            await consult.hangup()
            sys.exit("the caller hung up before the transfer")
        print("splicing the parties together ...", flush=True)
        try:
            await caller.attended_transfer(consult)
        except TransferFailed as exc:
            await caller.hangup()
            await consult.hangup()
            sys.exit(
                f"the transfer failed ({exc}): a switch transfers only a call it bridged, while"
                " both calls are up, so the caller has to reach the bot through the switch"
            )
        print("transferred — the bot is out of the call. bye", flush=True)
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


if __name__ == "__main__":
    asyncio.run(main())
