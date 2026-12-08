#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The ping the stack sends on a TCP connection between SIP messages."""

import asyncio
import contextlib
import time

import pytest

pytest.importorskip("baresip._native")

from baresip import Account, BaresipError, Config
from baresip.runtime import Runtime
from baresip.ua import UserAgent

PING = b"\r\n\r\n"
INTERVAL = 20


async def test_a_tcp_connection_is_sent_a_double_crlf_between_sip_messages():
    # The far end is a bare listener: it takes the connection and the INVITE,
    # never answers, and shows everything else this side sends on it.
    chunks: list[tuple[float, bytes]] = []
    start = time.monotonic()

    async def serve(reader, writer):
        with contextlib.suppress(ConnectionError):
            while chunk := await reader.read(4096):
                chunks.append((time.monotonic() - start, chunk))

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1"))
    try:
        ua = await UserAgent.create(
            runtime,
            Account(
                user="a",
                password="",
                domain=f"127.0.0.1:{port}",
                transport="tcp",
                reg_interval=0,
            ),
        )
        start = time.monotonic()
        call = await ua.dial(f"sip:b@127.0.0.1:{port};transport=tcp")

        while time.monotonic() - start < INTERVAL + 5:
            await asyncio.sleep(0.25)
            if any(chunk == PING for _, chunk in chunks):
                break

        assert chunks and chunks[0][1].startswith(b"INVITE ")
        pings = [at for at, chunk in chunks if chunk == PING]
        assert pings, "no ping reached the peer"
        assert INTERVAL - 2 <= pings[0] <= INTERVAL + 3
        with contextlib.suppress(BaresipError):
            await asyncio.wait_for(call.hangup(), 5)
    finally:
        await asyncio.wait_for(runtime.close(), 20)
        server.close()
