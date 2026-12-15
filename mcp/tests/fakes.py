#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""A stand-in for the binding's runtime, user agent and calls.

Each fake call echoes the audio written to it back as received audio when
``echo`` is set, the way the test switch's echo service does.
"""

import asyncio
from types import SimpleNamespace

from baresip import (
    CallBusy,
    CallState,
    CallTimeout,
    CloseCause,
    Event,
    NoLocalAddressError,
    TransferFailed,
)

RATE = 8000
FRAME_BYTES = RATE * 2 // 50  # 20 ms of mono 16-bit


class FakeAudio:
    def __init__(self, echo: bool):
        self.echo = echo
        self.stalled = False  # takes no audio, like a call on hold
        self.active = False
        self.rx = bytearray()
        self.sent = bytearray()

    def info(self):
        from baresip import AudioNotActive

        if not self.active:
            raise AudioNotActive("no audio")
        return SimpleNamespace(
            tx_ready=True,
            rx_ready=True,
            tx_sample_rate=RATE,
            tx_channels=1,
            rx_sample_rate=RATE,
            rx_channels=1,
            tx_buffered=0,
        )

    def write(self, pcm) -> int:
        if self.stalled:
            return 0
        chunk = bytes(pcm[: FRAME_BYTES * 2])
        self.sent += chunk
        if self.echo:
            self.rx += chunk
        return len(chunk)

    def read(self, max_bytes: int) -> bytes:
        data = bytes(self.rx[:max_bytes])
        del self.rx[:max_bytes]
        return data


class FakeCall:
    def __init__(
        self,
        peer: str,
        state: CallState,
        outcome: str = "answer",
        echo: bool = True,
        headers: dict | None = None,
    ):
        self.peer = peer
        self.state = state
        self.headers = headers or {}
        self.outcome = outcome
        self.audio = FakeAudio(echo)
        self.close_cause = None
        self.close_reason = None
        self.final_stats = None
        self.dtmf_sent = []
        self.transferred_to = None
        self._listeners = []
        self._dtmf = []
        self._rtcp = []

    def on(self, listener):
        self._listeners.append(listener)

    def on_dtmf(self, callback):
        self._dtmf.append(callback)

    def on_rtcp(self, callback):
        self._rtcp.append(callback)

    def _fire(self, event):
        for listener in list(self._listeners):
            listener(SimpleNamespace(event=event))

    def establish(self):
        self.state = CallState.ESTABLISHED
        self.audio.active = True
        self._fire(Event.CALL_ESTABLISHED)

    def close(self, cause: CloseCause, reason: str = ""):
        self.state = CallState.CLOSED
        self.audio.active = False
        self.close_cause = cause
        self.close_reason = reason
        self._fire(Event.CALL_CLOSED)

    def press(self, digit: str):
        for cb in self._dtmf:
            cb(SimpleNamespace(digit=digit, duration_ms=100))

    async def wait_established(self, timeout: float = 30):
        await asyncio.sleep(0)
        if self.outcome == "ring":  # nobody answers
            await asyncio.sleep(timeout)
            raise CallTimeout("no answer")
        if self.outcome == "busy":
            self.close(CloseCause.REJECTED, "486 Busy Here")
            raise CallBusy("call failed: 486 Busy Here")
        if self.state is not CallState.ESTABLISHED:
            self.establish()

    async def answer(self, **_):
        self.establish()

    async def hangup(self, headers=None):
        if self.state is not CallState.CLOSED:
            self.close(CloseCause.LOCAL_HANGUP)

    async def send_dtmf(self, digits: str):
        self.dtmf_sent.append(digits)

    async def transfer(self, uri: str, headers=None):
        if "refuse" in uri:
            raise TransferFailed("603 Decline")
        self.transferred_to = uri
        self.close(CloseCause.TRANSFERRED)


class FakeUA:
    def __init__(self, register_error: Exception | None = None):
        self.register_error = register_error
        self.registered = False
        self.calls: list[FakeCall] = []
        self.next_outcome = "answer"
        self.next_echo = True
        self._incoming = []

    async def register(self):
        if self.register_error:
            raise self.register_error
        self.registered = True

    async def unregister(self):
        self.registered = False

    def on_incoming(self, callback):
        self._incoming.append(callback)

    async def dial(self, uri: str, headers=None):
        await asyncio.sleep(0.01)  # the INVITE goes out through the SIP thread
        if "unreachable" in uri:
            raise NoLocalAddressError("no local address can reach 10.255.0.1")
        call = FakeCall(uri, CallState.OUTGOING, self.next_outcome, self.next_echo)
        call.dial_headers = headers
        self.calls.append(call)
        return call

    def ring(self, peer: str = "sip:caller@example.com", headers=None) -> FakeCall:
        call = FakeCall(peer, CallState.INCOMING, headers=headers)
        self.calls.append(call)
        for cb in self._incoming:
            cb(call)
        return call


class FakeRuntime:
    def __init__(self):
        self.config = None
        self.closed = False

    async def start(self, config):
        self.config = config

    async def close(self):
        self.closed = True


class FakeBinding:
    """Factories for :class:`baresip_mcp.phone.Phone`, keeping what they made."""

    def __init__(self, register_error: Exception | None = None):
        self.runtime = FakeRuntime()
        self.ua = FakeUA(register_error)
        self.account = None
        self.transfer_policy = None

    def runtime_factory(self):
        return self.runtime

    async def ua_factory(self, runtime, account, *, transfer_policy):
        self.account = account
        self.transfer_policy = transfer_policy
        return self.ua
