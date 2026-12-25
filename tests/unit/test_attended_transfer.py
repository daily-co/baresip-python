#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Attended transfer between three agents on loopback.

Alice calls bob (the transferee) and carol (the target), then splices
them with ``attended_transfer``. A proxy in front of one of them changes
what the far end shows: a transferee that does not advertise
``Supported: replaces``, or a target that ignores the Replaces header
and takes the transferee's call as a new one.
"""

import asyncio
import itertools

import pytest

native = pytest.importorskip("baresip._native")

from sip_proxy import SipProxy

from baresip import Account, CallState, Config, Runtime, UserAgent

_PORTS = itertools.count(15690)


@pytest.fixture
async def three_agents():
    """Alice, bob (executes transfer requests) and carol: ``(agents, address, port)``."""
    port = next(_PORTS)
    own = f"127.0.0.1:{port}"
    runtime = Runtime()
    await runtime.start(
        Config(
            net_interface="127.0.0.1",
            max_concurrent_calls=None,
            extra_config_text=f"sip_listen {own}\n",
        )
    )
    agents = {}
    for user in ("alice", "bob", "carol"):
        agents[user] = await UserAgent.create(
            runtime,
            Account(user=user, password="", domain=own, reg_interval=0),
            transfer_policy="auto" if user == "bob" else "manual",
        )
    yield agents, own, port
    await runtime.close()


async def connect(agents, user: str, uri: str):
    """Have alice call ``user`` at ``uri`` and wait until both ends are up."""
    incoming: asyncio.Queue = asyncio.Queue()
    agents[user].on_incoming(incoming.put_nowait)
    placed = await agents["alice"].dial(uri)
    received = await asyncio.wait_for(incoming.get(), 5)
    await received.answer()
    await placed.wait_established(timeout=5)
    await received.wait_established(timeout=5)
    return placed, received, incoming


async def closed(*calls) -> None:
    for _ in range(100):
        if all(call.state is CallState.CLOSED for call in calls):
            return
        await asyncio.sleep(0.05)
    raise AssertionError(
        f"still open: {[c.state for c in calls if c.state is not CallState.CLOSED]}"
    )


async def test_the_transfer_goes_out_when_the_transferee_does_not_advertise_replaces(
    three_agents,
):
    agents, own, port = three_agents
    proxy = SipProxy(("127.0.0.1", port), remove_supported="replaces")
    await proxy.start()
    try:
        original, _, _ = await connect(agents, "bob", f"sip:bob@127.0.0.1:{proxy.udp_port}")
        consult, carol, to_carol = await connect(agents, "carol", f"sip:carol@{own}")
        transferred: list = []
        agents["bob"].on_transfer_call(transferred.append)

        transfer = asyncio.create_task(original.attended_transfer(consult, timeout=10))
        replacing = await asyncio.wait_for(to_carol.get(), 5)
        await replacing.answer()
        await transfer

        await closed(original, consult, carol)
        await replacing.wait_established(timeout=5)
        assert transferred and transferred[0].state is CallState.ESTABLISHED
    finally:
        await proxy.close()


async def test_a_target_that_ignores_replaces_leaves_no_consultation_call(three_agents):
    agents, own, port = three_agents
    # Alice reaches carol through the proxy, so bob's call to carol does too,
    # and arrives without its Replaces header: carol sees a new call.
    proxy = SipProxy(("127.0.0.1", port), remove_headers=("Replaces",))
    await proxy.start()
    try:
        original, _, _ = await connect(agents, "bob", f"sip:bob@{own}")
        consult, carol, to_carol = await connect(
            agents, "carol", f"sip:carol@127.0.0.1:{proxy.udp_port}"
        )

        transfer = asyncio.create_task(original.attended_transfer(consult, timeout=10))
        new_call = await asyncio.wait_for(to_carol.get(), 5)
        await new_call.answer()
        await transfer

        await closed(original, consult, carol)
        assert new_call.state is CallState.ESTABLISHED
    finally:
        await proxy.close()
