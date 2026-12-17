#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""T9 — bridge roulette: two calls bridged, and everything that can interrupt it.

A bridge joins two calls on three threads: each call's receive thread
writes into the other call's transmit ring, and each transmit thread
drains its own. Whatever starts, ends or disturbs a bridge does so while
those threads run. Each round builds the two calls, keeps audio flowing
into all four ends from foreign threads, and then does one seeded-random
thing: bridge and hang up one end at a random moment, bridge and unbridge
in a tight loop, hold and resume under a bridge, bridge while a call is
closing, or leave the bridge standing for the teardown.

    caller  --first-->  bot  --second-->  target

Nothing may crash, hang or leak, and only the documented errors may be
raised. The last test closes the runtime with bridges still up.
"""

import asyncio
import contextlib
import threading
import time

import pytest
from torture_helpers import Bounds, drain_loop, expect_call_slots_empty, free_sip_address, scaled

from baresip import (
    Account,
    AudioBridged,
    AudioNotActive,
    AudioRestarted,
    BaresipError,
    BridgeError,
    CallState,
    Config,
    Runtime,
    StaleHandleError,
    UserAgent,
)

native = pytest.importorskip("baresip._native")

pytestmark = pytest.mark.torture

ROUNDS = 300
CHECK_EVERY = 50
CLOSE_ROUNDS = 30
PAIRS_AT_ONCE = 4

OWN = free_sip_address()
CONF = Config(
    net_interface="127.0.0.1",
    max_concurrent_calls=None,
    extra_config_text=f"sip_listen {OWN}\n",
)
CODECS = ("opus/48000/2", "g722/16000/1", "pcmu", "pcma")

# What an audio operation may raise while calls come, go and are bridged.
AUDIO_ERRORS = (AudioNotActive, AudioRestarted, AudioBridged)
# What bridging may raise when the other side of the race won.
BRIDGE_ERRORS = (BridgeError, StaleHandleError)


async def wait_closed(calls, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while any(c.state is not CallState.CLOSED for c in calls):
        assert asyncio.get_running_loop().time() < deadline, "a call never closed"
        await asyncio.sleep(0.005)


class Agents:
    """A caller, the bot and a target on one runtime."""

    def __init__(self):
        self.at_bot: asyncio.Queue = asyncio.Queue()
        self.at_target: asyncio.Queue = asyncio.Queue()

    async def start(self, runtime, rng, suffix: str = ""):
        def account(user, codecs):
            return Account(
                user=user + suffix, password="", domain=OWN, reg_interval=0, audio_codecs=codecs
            )

        self.suffix = suffix
        self.caller = await UserAgent.create(runtime, account("c", (rng.choice(CODECS),)))
        self.bot = await UserAgent.create(runtime, account("b", CODECS))
        self.target = await UserAgent.create(runtime, account("t", (rng.choice(CODECS),)))
        self.bot.on_incoming(self.at_bot.put_nowait)
        self.target.on_incoming(self.at_target.put_nowait)
        return self

    async def calls(self):
        """Both calls established: (caller's end, bot's first, bot's second, target's end)."""
        caller_call = await self.caller.dial(f"sip:b{self.suffix}@{OWN}")
        first = await asyncio.wait_for(self.at_bot.get(), 5)
        await first.answer()
        await caller_call.wait_established()
        await first.wait_established()
        second = await self.bot.dial(f"sip:t{self.suffix}@{OWN}")
        target_call = await asyncio.wait_for(self.at_target.get(), 5)
        await target_call.answer()
        await second.wait_established()
        await target_call.wait_established()
        return caller_call, first, second, target_call


class Writers:
    """Foreign threads that write into, and read from, every end of the calls.

    The far ends give the bridge audio to carry. The bot's own ends are
    written and read too: that is the application racing the bridge for the
    same rings, and it must only ever see the documented errors.
    """

    def __init__(self, calls):
        self.stop = threading.Event()
        self.unexpected: list[BaseException] = []
        self.threads = [
            threading.Thread(target=self._run, args=(call,), name="t9-audio", daemon=True)
            for call in calls
        ]
        for thread in self.threads:
            thread.start()

    def _run(self, call):
        pcm = b"\x10\x00" * 160
        while not self.stop.is_set():
            try:
                call.audio.write(pcm)
                call.audio.read(4096)
            except AUDIO_ERRORS:
                pass
            except BaseException as error:  # noqa: BLE001 - reported by the test
                self.unexpected.append(error)
                return
            time.sleep(0.004)

    def finish(self):
        self.stop.set()
        for thread in self.threads:
            thread.join(5)
            assert not thread.is_alive(), "an audio thread never ended"
        assert not self.unexpected, f"audio raised {self.unexpected[0]!r}"


async def hang_up(*calls):
    for call in calls:
        with contextlib.suppress(BaresipError):
            await call.hangup()


async def one_round(rng, agents):
    caller_call, first, second, target_call = await agents.calls()
    ends = (caller_call, first, second, target_call)
    writers = Writers(ends)
    try:
        roll = rng.random()
        if roll < 0.30:
            # Bridge, then one end goes at a random moment.
            await first.bridge(second)
            await asyncio.sleep(rng.random() * 0.15)
            gone = rng.choice(ends)
            await hang_up(gone)
            await wait_closed([gone])
            assert first.bridged_with is None or first.state is CallState.ESTABLISHED
        elif roll < 0.55:
            # Bridge and unbridge in a tight loop, from either call.
            for _ in range(rng.randrange(5, 40)):
                a, b = rng.sample((first, second), 2)
                await a.bridge(b)
                if rng.random() < 0.5:
                    await asyncio.sleep(rng.random() * 0.01)
                await rng.choice((first, second)).unbridge()
            assert first.bridged_with is None and second.bridged_with is None
        elif roll < 0.75:
            # Renegotiate under a bridge: the streams are replaced each time.
            await first.bridge(second)
            for _ in range(rng.randrange(2, 8)):
                holder = rng.choice((caller_call, target_call))
                with contextlib.suppress(BaresipError):
                    await holder.hold()
                await asyncio.sleep(rng.random() * 0.03)
                with contextlib.suppress(BaresipError):
                    await holder.resume()
            assert first.bridged_with is second
        elif roll < 0.90:
            # Bridge while one of the two calls is closing.
            closing = asyncio.ensure_future(hang_up(rng.choice(ends)))
            await asyncio.sleep(rng.random() * 0.005)
            with contextlib.suppress(*BRIDGE_ERRORS):
                await first.bridge(second)
            await closing
        else:
            # Leave the bridge standing: the teardown below ends it.
            await first.bridge(second)
            await asyncio.sleep(rng.random() * 0.05)
    finally:
        await hang_up(*ends)
        await wait_closed(ends)
        writers.finish()
    assert all(call.bridged_with is None for call in ends)


async def test_bridge_roulette(rng):
    runtime = Runtime()
    await runtime.start(CONF)
    try:
        agents = await Agents().start(runtime, rng)
        # Warm up: the first calls allocate what later ones reuse.
        for _ in range(scaled(20)):
            await one_round(rng, agents)
        await drain_loop()
        bounds = Bounds()
        rounds = scaled(ROUNDS)
        for i in range(1, rounds + 1):
            await one_round(rng, agents)
            if i % CHECK_EVERY == 0 or i == rounds:
                await drain_loop()
                # The allocator's own curve: rounds of two calls and four
                # audio threads climb about 5 MiB over the first hundred
                # and fall back later, with or without a bridge (measured
                # on macOS: 52 -> 57 -> 47 MiB over 300 unbridged rounds).
                bounds.check(f"round {i}", allowance_kb=8 * 1024)
                await expect_call_slots_empty(runtime, f"round {i}", ua=3)
    finally:
        await asyncio.wait_for(runtime.close(), 15)


async def test_several_bridges_at_once(rng):
    runtime = Runtime()
    await runtime.start(CONF)
    try:
        groups = [await Agents().start(runtime, rng, suffix=str(n)) for n in range(PAIRS_AT_ONCE)]
        for _ in range(scaled(40)):
            await asyncio.gather(*(one_round(rng, group) for group in groups))
        await drain_loop()
        await expect_call_slots_empty(runtime, "end", ua=3 * PAIRS_AT_ONCE)
    finally:
        await asyncio.wait_for(runtime.close(), 15)


async def test_the_runtime_closes_with_bridges_standing(rng):
    for _ in range(scaled(CLOSE_ROUNDS)):
        runtime = Runtime()
        await runtime.start(CONF)
        agents = await Agents().start(runtime, rng)
        ends = await agents.calls()
        writers = Writers(ends)
        try:
            await ends[1].bridge(ends[2])
            await asyncio.sleep(rng.random() * 0.1)
        finally:
            await asyncio.wait_for(runtime.close(), 15)
            writers.finish()
