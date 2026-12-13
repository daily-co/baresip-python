#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Transfer a caller by bridging: the bot connects two calls and stays.

A bot that hands a caller to a human agent can ask the caller's side to
call the agent (``call.transfer``, example 11), or splice two calls with
``call.attended_transfer`` (example 07). Both need the far end to carry
out a transfer request, and many don't. Bridging needs nothing from
either far end: the bot places the second call itself and connects the
audio of the two with ``call.bridge(other)``. The audio stays in the
native layer, across codecs, sample rates and encryption.

The bot stays in the middle for as long as the two parties talk, so it
does three jobs that a transfer request would leave to the far end:

- it forwards DTMF, which is not audio and is not carried by the bridge;
- it keeps its process alive until one side hangs up;
- it hangs up the other call when one side does.

This example plays all three parties in one process, on loopback, with
no server:

- the **caller** calls the bot, then presses keys and hangs up;
- the **bot** answers, plays a short tone, calls the agent with a name
  the agent's phone can show, and bridges the two calls;
- the **agent** answers and prints the digits it receives.

    python 12_bridged_transfer.py

See "Bridging two calls" in the README.
"""

import asyncio
import math
import struct

from baresip import (
    Account,
    AudioBridged,
    Config,
    Event,
    Runtime,
    UserAgent,
)

ADDRESS = "127.0.0.1:5791"


def closed(call) -> asyncio.Future:
    """A future that completes when ``call`` closes."""
    future = asyncio.get_running_loop().create_future()
    call.on(lambda e: e.event is Event.CALL_CLOSED and not future.done() and future.set_result(0))
    return future


def tone(rate: int, seconds: float, hz: int = 440) -> bytes:
    """A sine tone as 16-bit mono PCM."""
    return b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * hz * i / rate)))
        for i in range(int(rate * seconds))
    )


async def main():
    runtime = Runtime()
    await runtime.start(
        Config(
            net_interface="127.0.0.1",
            # All three parties live in this one process, so their calls
            # add up past the default limit.
            max_concurrent_calls=None,
            extra_config_text=f"sip_listen {ADDRESS}\n",
        )
    )
    try:
        agents = {}
        for user in ("bot", "caller", "agent"):
            agents[user] = await UserAgent.create(
                runtime, Account(user=user, password="", domain=ADDRESS, reg_interval=0)
            )
        to_bot: asyncio.Queue = asyncio.Queue()
        to_agent: asyncio.Queue = asyncio.Queue()
        agents["bot"].on_incoming(to_bot.put_nowait)
        agents["agent"].on_incoming(to_agent.put_nowait)

        # The caller rings the bot, and the bot answers.
        callers_call = await agents["caller"].dial(f"sip:bot@{ADDRESS}")
        first = await to_bot.get()
        await first.answer()
        await callers_call.wait_established()
        await first.wait_established()
        await asyncio.sleep(0.3)  # the call's audio is up
        print("bot: talking to the caller", flush=True)

        # Until the bridge, the call's audio is the bot's: here, a short
        # tone where a real bot would say "connecting you now".
        first.audio.write(tone(first.audio.info().tx_sample_rate, 0.5))

        # The bot calls the agent. The name is for the agent's phone.
        second = await agents["bot"].dial(f"sip:agent@{ADDRESS}", display_name="Dana, refund")
        agents_call = await to_agent.get()
        await agents_call.answer()
        await second.wait_established()
        await agents_call.wait_established()
        await asyncio.sleep(0.3)  # the second call's audio is up

        await first.bridge(second)
        print(f"bot: caller bridged with {first.bridged_with.peer}", flush=True)

        # The bridge owns both calls' audio now.
        try:
            first.audio.write(tone(first.audio.info().tx_sample_rate, 0.1))
        except AudioBridged:
            print("bot: my audio is off while the calls are bridged", flush=True)

        # Digits are not audio: the bot passes them on, both ways.
        def forward(to):
            return lambda event: asyncio.ensure_future(to.send_dtmf(event.digit))

        first.on_dtmf(forward(second))
        second.on_dtmf(forward(first))

        received: list[str] = []
        agents_call.on_dtmf(lambda event: received.append(event.digit))

        # The caller and the agent talk; the caller presses keys.
        await callers_call.send_dtmf("42#")
        await asyncio.sleep(2)
        print(f"agent: received digits {''.join(received)!r}", flush=True)

        stats = first.audio.stats()
        print(
            f"bot: bridge slips so far: {stats.bridge_dropped_frames} dropped, "
            f"{stats.bridge_gap_frames} filled with silence",
            flush=True,
        )

        # The caller hangs up. The bridge ends with the call, and the bot
        # ends the other one.
        first_closed, second_closed = closed(first), closed(second)
        await callers_call.hangup()
        done, _ = await asyncio.wait(
            [first_closed, second_closed], return_when=asyncio.FIRST_COMPLETED
        )
        remaining = second if first_closed in done else first
        await remaining.hangup()
        await asyncio.wait_for(asyncio.gather(first_closed, second_closed), 5)
        print(
            f"bot: caller's call closed ({first.close_cause.value}), "
            f"agent's call closed ({second.close_cause.value})",
            flush=True,
        )
    finally:
        await runtime.close()


if __name__ == "__main__":
    asyncio.run(main())
