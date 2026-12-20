#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""AMR-NB and AMR-WB: calls between two agents, and offers written by hand.

Our own offer leaves the packing and the bitrates open, so a call between
two agents is always bandwidth-efficient at the highest bitrate. What other
systems ask for (octet-aligned packets, a ``mode-set``, checksums) comes
from a caller written out here, whose packets the tests can look at.
"""

import asyncio
import contextlib
import itertools
import re

import pytest

pytest.importorskip("baresip._native")

from built_modules import HAS_AMR
from pcm_helpers import carries, drain, seconds_heard

from baresip import BaresipError

if not HAS_AMR:
    pytest.skip("this build has no AMR", allow_module_level=True)

NB, WB = "amr", "amr-wb"
PCMU = "a=rtpmap:0 PCMU/8000\r\n"


def amr_line(codec: str = WB, fmtp: str = "") -> str:
    """The SDP lines offering one AMR codec as payload type 96."""
    name = "AMR-WB/16000" if codec == WB else "AMR/8000"
    return f"a=rtpmap:96 {name}\r\n" + (f"a=fmtp:96 {fmtp}\r\n" if fmtp else "")


# Bits before the speech, as (mode request, frame header), and the speech
# bits of a frame at the highest bitrate.
_HEADER = {"aligned": (8, 8), "efficient": (4, 6)}
_SPEECH = {WB: 477, NB: 244}


def one_packet(payloads: list[bytes], codec: str, packing: str) -> bytes:
    """The frames of several payloads of one frame each, in one payload."""
    request, header = _HEADER[packing]
    bits = [f"{int.from_bytes(p, 'big'):0{8 * len(p)}b}" for p in payloads]
    headers = [b[request : request + header] for b in bits]
    speech = [b[request + header :] for b in bits]
    if packing == "efficient":  # no padding between the frames
        speech = [s[: _SPEECH[codec]] for s in speech]
    # The first bit of a header says that another frame follows.
    headers = ["1" + h[1:] for h in headers[:-1]] + headers[-1:]
    packet = bits[0][:request] + "".join(headers) + "".join(speech)
    packet += "0" * (-len(packet) % 8)
    return int(packet, 2).to_bytes(len(packet) // 8, "big")


class Phone:
    """A phone written by hand: it offers what a test says and echoes its audio.

    ``payloads`` holds the RTP payloads it received, ``requests`` the
    requests the other side sent inside the call. ``join``, when set, makes
    one payload of every two it echoes, and ``cut`` is the number of bytes
    it keeps of each. ``recorded``, when set, is AMR-WB payloads that it
    sends as payload type 96 in place of an echo.
    """

    _calls = itertools.count(1)

    def __init__(self, own: str):
        self.own = own
        self.host, port = own.split(":")
        self.port = int(port)
        self.payloads: list[bytes] = []
        self.requests: asyncio.Queue = asyncio.Queue()
        self._responses: asyncio.Queue = asyncio.Queue()
        self._call_id = f"amr-{next(self._calls)}-{port}"
        self._cseq = 0
        self._to = f"<sip:bot@{own}>"
        self._media = ""
        self.join = None
        self.cut: int | None = None
        self.recorded: list[bytes] = []
        self._held: list[bytes] = []
        self._sequence = itertools.count()

    def _echo(self, packet: bytes, addr):
        self._held.append(packet[12:])
        if self.join and len(self._held) < 2:
            return
        payload = self.join(self._held) if self.join else self._held[0]
        self._held = []
        number = next(self._sequence)
        sequence = (number & 0xFFFF).to_bytes(2, "big")
        if self.recorded:
            # Twice as many samples in a packet as in the PCMU it answers.
            stamp = (int.from_bytes(packet[4:8], "big") + 160 * number) & 0xFFFFFFFF
            header = b"\x80\x60" + sequence + stamp.to_bytes(4, "big") + packet[8:12]
            self._rtp.sendto(header + self.recorded[number % len(self.recorded)], addr)
            return
        self._rtp.sendto(packet[:2] + sequence + packet[4:12] + payload[: self.cut], addr)

    async def open(self):
        loop = asyncio.get_running_loop()
        phone = self

        class Sip(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                phone._sip_received(data.decode(errors="replace"))

        class Rtp(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                phone.payloads.append(data[12:])
                phone._echo(data, addr)

        local = ("127.0.0.1", 0)
        self._sip, _ = await loop.create_datagram_endpoint(Sip, local_addr=local)
        self._rtp, _ = await loop.create_datagram_endpoint(Rtp, local_addr=local)
        self.me = f"127.0.0.1:{self._sip.get_extra_info('sockname')[1]}"
        self.rtp_port = self._rtp.get_extra_info("sockname")[1]

    def close(self):
        self._sip.close()
        self._rtp.close()

    def _sdp(self) -> str:
        types = " ".join(re.findall(r"a=rtpmap:(\d+) ", self._media))
        return (
            f"v=0\r\no=- 1 {self._cseq} IN IP4 127.0.0.1\r\ns=-\r\nc=IN IP4 127.0.0.1\r\n"
            f"t=0 0\r\nm=audio {self.rtp_port} RTP/AVP {types}\r\n{self._media}"
        )

    def _send(self, text: str):
        self._sip.sendto(text.encode(), (self.host, self.port))

    def _request(self, method: str, branch: str, body: str = ""):
        kind = "Content-Type: application/sdp\r\n" if body else ""
        self._send(
            f"{method} sip:bot@{self.own} SIP/2.0\r\n"
            f"Via: SIP/2.0/UDP {self.me};branch=z9hG4bK{self._call_id}{branch}\r\n"
            f"From: <sip:hand@{self.me}>;tag=hand\r\nTo: {self._to}\r\n"
            f"Call-ID: {self._call_id}\r\nCSeq: {self._cseq} {method}\r\n"
            f"Contact: <sip:hand@{self.me}>\r\nMax-Forwards: 70\r\n"
            f"{kind}Content-Length: {len(body)}\r\n\r\n{body}"
        )

    def _sip_received(self, message: str):
        if message.startswith("SIP/2.0"):
            self._responses.put_nowait(message)
            return
        method = message.split(" ", 1)[0]
        if method == "ACK":
            return
        self.requests.put_nowait(message)
        kept = ("via:", "from:", "to:", "call-id:", "cseq:")
        lines = message.split("\r\n\r\n", 1)[0].split("\r\n")[1:]
        head = "\r\n".join(line for line in lines if line.lower().startswith(kept))
        body = self._sdp() if method == "INVITE" else ""
        kind = "Content-Type: application/sdp\r\n" if body else ""
        self._send(
            f"SIP/2.0 200 OK\r\n{head}\r\nContact: <sip:hand@{self.me}>\r\n"
            f"{kind}Content-Length: {len(body)}\r\n\r\n{body}"
        )

    async def invite(self, media: str) -> tuple[int, str]:
        """Offer ``media``, in a new call or in the one that is up.

        Returns the final status and the answer's SDP.
        """
        self._media = media
        self._cseq += 1
        branch = f"i{self._cseq}"
        self._request("INVITE", branch, self._sdp())
        while True:
            response = await asyncio.wait_for(self._responses.get(), 5)
            status = int(response.split(" ")[1])
            if f"CSeq: {self._cseq} INVITE" in response and status >= 200:
                break
        if status < 300:
            to = next(x for x in response.split("\r\n") if x.lower().startswith("to:"))
            self._to = to.split(":", 1)[1].strip()
            branch += "ack"
        self._request("ACK", branch)
        return status, response.split("\r\n\r\n", 1)[1]


@pytest.fixture
async def phone(local_stack):
    """``await phone(media)`` calls a bot that takes AMR and PCMU.

    Returns (the phone, the bot's call or None, the status, the answer).
    """
    agent, own, _ = local_stack
    phones = []
    answered: list = []
    bot = await agent("bot", audio_codecs=(WB, NB, "pcmu"))

    def on_incoming(incoming):
        answered.append(incoming)
        asyncio.ensure_future(incoming.answer())

    bot.on_incoming(on_incoming)

    async def call(media: str):
        answered.clear()
        hand = Phone(own)
        phones.append(hand)
        await hand.open()
        status, answer = await hand.invite(media)
        received = answered[0] if answered else None
        if received is not None:
            await received.wait_established(timeout=5)
            await asyncio.sleep(0.5)
        return hand, received, status, answer

    yield call
    for hand in phones:
        hand.close()


def fmtp_of(sdp: str) -> str:
    """The parameters the SDP gives the AMR payload type, or an empty string."""
    line = next((x for x in sdp.split("\r\n") if x.startswith("a=fmtp:96 ")), "")
    return line.removeprefix("a=fmtp:96 ")


@pytest.mark.parametrize(
    ("codec", "name", "rate"), [(WB, "AMR-WB/16000", 16000), (NB, "AMR/8000", 8000)]
)
async def test_a_call_on_amr_carries_audio_both_ways(local_stack, codec, name, rate):
    agent, own, invites = local_stack
    caller = await agent("a", audio_codecs=(codec,))
    callee = await agent("b", audio_codecs=(codec,))
    incoming: asyncio.Queue = asyncio.Queue()
    callee.on_incoming(incoming.put_nowait)

    placed = await caller.dial(f"sip:b@{own}")
    received = await asyncio.wait_for(incoming.get(), 5)
    await received.answer()
    await placed.wait_established()
    await received.wait_established()
    await asyncio.sleep(0.5)

    # The offer takes any packing and any bitrate, so it names neither.
    offer = invites.sent[0]
    assert f" {name}" in offer
    assert "octet-align" not in offer and "mode-set" not in offer
    info = placed.audio.info()
    assert (info.tx_sample_rate, info.rx_sample_rate) == (rate, rate)
    assert await carries(placed, received, 440)
    assert await carries(received, placed, 1000)

    await placed.hold()
    await placed.resume()
    await asyncio.sleep(0.5)
    assert await carries(placed, received, 440)
    assert await carries(received, placed, 1000)
    await placed.hangup()


# The highest bitrate's payload (RFC 4867, 4.3 and 4.4): four bits of mode
# request, 15 for none, then six bits that name the frame's mode, then the
# speech. Octet-aligned pads the first two to a byte each.
@pytest.mark.parametrize(
    ("codec", "fmtp", "size", "header"),
    [
        (WB, "", 61, 0b1111_0_1000_1 << 6),
        (WB, "octet-align=1", 62, 0b1111_0000_0_1000_1_00),
        (NB, "octet-align=1", 33, 0b1111_0000_0_0111_1_00),
    ],
)
async def test_the_answer_takes_the_packing_offered(phone, codec, fmtp, size, header):
    hand, received, status, answer = await phone(amr_line(codec, fmtp))

    assert status == 200
    assert fmtp_of(answer) == fmtp
    assert await carries(received, received, 440)
    assert {len(p) for p in hand.payloads} == {size}
    mask = 0xFFFF if fmtp else 0xFFC0  # the rest of the second byte is speech
    assert {int.from_bytes(p[:2], "big") & mask for p in hand.payloads} == {header}


# In the NB modes here the last bits of the speech take a byte more than the
# encoder's own output has.
@pytest.mark.parametrize(
    ("codec", "modes", "size"),
    [(WB, "0,1,2", 33), (NB, "0", 14), (NB, "0,1", 15), (NB, "0,5", 22)],
)
async def test_the_answer_repeats_the_mode_set_and_keeps_to_it(phone, codec, modes, size):
    hand, received, _status, answer = await phone(amr_line(codec, f"mode-set={modes}"))

    assert fmtp_of(answer) == f"mode-set={modes}"
    assert await carries(received, received, 440)
    assert {len(p) for p in hand.payloads} == {size}


@pytest.mark.parametrize("fmtp", ["crc=1", "robust-sorting=1", "interleaving=30"])
async def test_a_payload_format_we_lack_is_left_out_of_the_answer(phone, fmtp):
    _hand, received, status, answer = await phone(amr_line(WB, f"octet-align=1; {fmtp}") + PCMU)

    assert status == 200
    assert "PCMU" in answer and "AMR" not in answer
    assert received.audio.info().rx_sample_rate == 8000


async def test_an_offer_of_only_such_a_format_is_refused(phone):
    _hand, received, status, _answer = await phone(amr_line(WB, "octet-align=1; crc=1"))

    assert received is None
    assert status == 488


async def test_one_calls_packing_does_not_reach_another_calls_offer(local_stack, phone):
    agent, own, invites = local_stack
    _hand, _received, status, _answer = await phone(amr_line(WB, "octet-align=1"))
    assert status == 200

    other = await agent("other", audio_codecs=(WB,))
    call = await other.dial(f"sip:nobody@{own}")
    await asyncio.sleep(0.5)
    with contextlib.suppress(BaresipError):
        await call.hangup()

    assert "AMR-WB/16000" in invites.sent[-1]
    assert "octet-align" not in invites.sent[-1]


async def test_two_calls_keep_their_own_packing(phone):
    aligned, first, _, _ = await phone(amr_line(WB, "octet-align=1"))
    efficient, second, _, _ = await phone(amr_line(WB))

    assert await carries(first, first, 440)
    assert await carries(second, second, 1000)
    assert {len(p) for p in aligned.payloads} == {62}
    assert {len(p) for p in efficient.payloads} == {61}


async def test_a_renegotiated_packing_takes_effect(phone):
    hand, received, _status, _answer = await phone(amr_line(WB))

    status, answer = await hand.invite(amr_line(WB, "octet-align=1; mode-set=2"))
    assert status == 200
    assert fmtp_of(answer) == "octet-align=1;mode-set=2"
    await asyncio.sleep(0.5)
    hand.payloads.clear()
    assert await carries(received, received, 440)
    assert {len(p) for p in hand.payloads} == {34}


async def test_holding_a_call_offers_the_packing_it_has(phone):
    hand, received, _status, _answer = await phone(amr_line(WB, "octet-align=1"))

    await received.hold()
    offer = await asyncio.wait_for(hand.requests.get(), 5)
    assert offer.startswith("INVITE ")
    assert fmtp_of(offer) == "octet-align=1"
    await received.resume()
    await asyncio.sleep(0.5)
    hand.payloads.clear()
    assert await carries(received, received, 440)
    assert {len(p) for p in hand.payloads} == {62}


@pytest.mark.parametrize("codec", [WB, NB])
@pytest.mark.parametrize("ptime", [30, 40, 60])
async def test_amr_keeps_its_packet_time_whatever_is_offered(phone, codec, ptime):
    hand, received, _status, answer = await phone(amr_line(codec) + f"a=ptime:{ptime}\r\n")

    assert "a=ptime:20\r\n" in answer
    assert await carries(received, received, 440)
    assert {len(p) for p in hand.payloads} == {61 if codec == WB else 32}


PTIME_40 = "a=ptime:40\r\n"


@pytest.mark.parametrize(
    ("before", "after", "ptime"),
    [
        (amr_line(WB), amr_line(WB) + PTIME_40, 20),
        (PCMU + PTIME_40, amr_line(WB) + PTIME_40, 20),
        (PCMU + PTIME_40, amr_line(NB) + PTIME_40, 20),
        (PCMU + PTIME_40, amr_line(NB), 20),
        (amr_line(NB) + PTIME_40, PCMU + PTIME_40, 40),
    ],
    ids=["amr-wb", "pcmu to amr-wb", "pcmu to amr", "pcmu to amr, no ptime", "amr to pcmu"],
)
async def test_audio_flows_after_a_packet_time_is_renegotiated(phone, before, after, ptime):
    hand, received, _status, _answer = await phone(before)

    status, answer = await hand.invite(after)
    assert status == 200
    assert f"a=ptime:{ptime}\r\n" in answer
    await asyncio.sleep(0.5)
    assert await carries(received, received, 440)


async def test_an_account_with_another_packet_time_can_use_amr(local_stack):
    agent, own, invites = local_stack
    caller = await agent("a", audio_codecs=(WB,), extra_params=("ptime=40",))
    callee = await agent("b", audio_codecs=(WB,))
    callee.on_incoming(lambda incoming: asyncio.ensure_future(incoming.answer()))

    placed = await caller.dial(f"sip:b@{own}")
    await placed.wait_established()
    await asyncio.sleep(0.5)

    assert "a=ptime:40" in invites.sent[0]
    assert placed.audio.info().tx_ptime_ms == 20
    await placed.hangup()


@pytest.mark.parametrize("codec", [WB, NB])
@pytest.mark.parametrize("packing", ["efficient", "aligned"])
async def test_every_frame_of_a_packet_is_played(phone, codec, packing):
    fmtp = "octet-align=1" if packing == "aligned" else ""
    hand, received, _status, _answer = await phone(amr_line(codec, fmtp))

    hand.join = lambda payloads: one_packet(payloads, codec, packing)
    await asyncio.sleep(0.2)
    assert await carries(received, received, 440)
    assert await seconds_heard(received, 2.0) > 1.5


async def test_the_far_end_may_change_to_another_codec_of_the_answer(phone):
    hand, received, _status, _answer = await phone(amr_line(WB, "octet-align=1"))
    assert await carries(received, received, 440)
    tone = hand.payloads[-50:]

    hand, received, _status, _answer = await phone(PCMU + amr_line(WB, "octet-align=1"))
    assert received.audio.info().rx_sample_rate == 8000
    hand.recorded = tone
    await asyncio.sleep(0.2)
    assert await carries(received, received, 440)
    assert received.audio.info().rx_sample_rate == 16000


@pytest.mark.parametrize("codec", [WB, NB])
@pytest.mark.parametrize("fmtp", ["", "octet-align=1"])
async def test_a_packet_cut_short_is_not_played(phone, codec, fmtp):
    hand, received, _status, _answer = await phone(amr_line(codec, fmtp))

    for size in (1, 2, 10, len(hand.payloads[0]) - 1):
        hand.cut = size
        await asyncio.sleep(0.3)  # what was on its way is played
        drain(received)
        await asyncio.sleep(0.2)
        assert received.audio.read(1 << 16) == b"", size

    hand.cut = None
    assert await carries(received, received, 440)
