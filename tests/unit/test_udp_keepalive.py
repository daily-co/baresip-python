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


def bare_peer() -> socket.socket:
    peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    peer.bind(("127.0.0.1", 0))
    peer.setblocking(False)
    return peer


def request(method: str, to_port: int, from_port: int, body: str = "") -> bytes:
    lines = [
        f"{method} sip:a@127.0.0.1:{to_port} SIP/2.0",
        f"Via: SIP/2.0/UDP 127.0.0.1:{from_port};branch=z9hG4bK{method.lower()}{from_port};rport",
        "Max-Forwards: 70",
        "From: <sip:probe@127.0.0.1>;tag=1",
        f"To: <sip:a@127.0.0.1:{to_port}>",
        f"Call-ID: probe-{method.lower()}-{from_port}",
        f"CSeq: 1 {method}",
        f"Contact: <sip:probe@127.0.0.1:{from_port}>",
    ]
    if body:
        lines.append("Content-Type: application/sdp")
    lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n" + body).encode()


SDP = (
    "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n"
    "m=audio 40000 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\n"
)


async def received(peer: socket.socket, seconds: float) -> list[bytes]:
    """Everything that reaches ``peer`` in ``seconds``."""
    loop = asyncio.get_running_loop()
    got, end = [], time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        with contextlib.suppress(TimeoutError):
            got.append(await asyncio.wait_for(loop.sock_recv(peer, 4096), left))
    return got


@pytest.fixture
async def agent():
    """A user agent on a known port, and the calls it receives."""
    probe = bare_peer()
    port = probe.getsockname()[1]
    probe.close()
    runtime = Runtime()
    await runtime.start(
        Config(net_interface="127.0.0.1", extra_config_text=f"sip_listen 127.0.0.1:{port}\n")
    )
    try:
        ua = await UserAgent.create(
            runtime, Account(user="a", password="", domain=f"127.0.0.1:{port}", reg_interval=0)
        )
        incoming: asyncio.Queue = asyncio.Queue()
        ua.on_incoming(incoming.put_nowait)
        yield ua, port, incoming
    finally:
        await runtime.close()


async def test_answering_a_stranger_does_not_start_a_keepalive(agent):
    _, port, _ = agent
    stranger = bare_peer()
    try:
        stranger.sendto(request("OPTIONS", port, stranger.getsockname()[1]), ("127.0.0.1", port))

        got = await received(stranger, INTERVAL + 5)

        assert got and got[0].startswith(b"SIP/2.0 "), "the request was not answered"
        assert KEEPALIVE not in got
    finally:
        stranger.close()


async def test_a_call_this_side_received_is_kept_alive(agent):
    # This side sends the caller only responses; the call itself asks for
    # the keepalive.
    _, port, incoming = agent
    caller = bare_peer()
    try:
        caller.sendto(request("INVITE", port, caller.getsockname()[1], SDP), ("127.0.0.1", port))
        call = await asyncio.wait_for(incoming.get(), 5)

        got = await received(caller, INTERVAL + 5)

        assert KEEPALIVE in got
        with contextlib.suppress(BaresipError):
            await call.reject()
    finally:
        caller.close()


async def test_a_full_table_makes_room_for_a_new_peer(agent):
    ua, _, _ = agent
    loop = asyncio.get_running_loop()
    peers = [bare_peer() for _ in range(33)]  # one more than the stack keeps alive
    try:
        for peer in peers:
            call = await ua.dial(f"sip:b@127.0.0.1:{peer.getsockname()[1]}")
            assert (await asyncio.wait_for(loop.sock_recv(peer, 4096), 5)).startswith(b"INVITE ")
            with contextlib.suppress(BaresipError):
                await call.hangup()
        oldest, newest = peers[0], peers[-1]
        await received(oldest, 0.5)  # whatever was sent before it gave way

        old, new = await asyncio.gather(
            received(oldest, INTERVAL + 5), received(newest, INTERVAL + 5)
        )

        assert KEEPALIVE in new, "the newest peer is not kept alive"
        assert KEEPALIVE not in old, "the oldest peer was not dropped"
    finally:
        for peer in peers:
            peer.close()
