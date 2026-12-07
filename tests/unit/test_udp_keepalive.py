#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The keepalive the stack sends to a UDP peer between SIP messages."""

import asyncio
import contextlib
import socket
import time

import pytest

pytest.importorskip("baresip._native")

from baresip import Account, BaresipError, Config
from baresip.runtime import Runtime
from baresip.ua import UserAgent

KEEPALIVE = b"\r\n\r\n"
INTERVAL = 15


async def test_a_udp_peer_is_sent_a_double_crlf_between_sip_messages():
    # The far end is a bare socket: it gets the INVITE, never answers, and
    # shows everything else this side sends it.
    peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    peer.bind(("127.0.0.1", 0))
    peer.setblocking(False)
    port = peer.getsockname()[1]
    loop = asyncio.get_running_loop()
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1"))
    try:
        ua = await UserAgent.create(
            runtime, Account(user="a", password="", domain=f"127.0.0.1:{port}", reg_interval=0)
        )
        start = time.monotonic()
        call = await ua.dial(f"sip:b@127.0.0.1:{port}")

        first = await asyncio.wait_for(loop.sock_recv(peer, 4096), 5)
        assert first.startswith(b"INVITE ")

        keepalive_after = None
        while time.monotonic() - start < INTERVAL + 5:
            with contextlib.suppress(TimeoutError):
                if await asyncio.wait_for(loop.sock_recv(peer, 4096), 1) == KEEPALIVE:
                    keepalive_after = time.monotonic() - start
                    break

        assert keepalive_after is not None, "no keepalive reached the peer"
        assert INTERVAL - 2 <= keepalive_after <= INTERVAL + 3
        with contextlib.suppress(BaresipError):
            await call.hangup()
    finally:
        await runtime.close()
        peer.close()
