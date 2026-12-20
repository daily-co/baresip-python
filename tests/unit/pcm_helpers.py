#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Sending a tone into one call and measuring it on another, for unit tests."""

import asyncio
import contextlib
import functools
import math
import os
import struct
import sys
import time

import pytest

from baresip.errors import BaresipError


@functools.lru_cache(maxsize=32)
def _one_second(freq: int, rate: int, channels: int) -> bytes:
    out = bytearray()
    for i in range(rate):
        value = int(12000 * math.sin(2 * math.pi * freq * i / rate))
        out += struct.pack("<h", value) * channels
    return bytes(out)


def tone(freq: int, rate: int, channels: int, samples: int, start: int = 0) -> bytes:
    """``samples`` frames of a sine at ``freq`` Hz, the same on every channel.

    Cut from one cached second of the tone, so a sender never falls behind
    its own arithmetic: ``freq`` is a whole number of hertz, and the tone
    repeats every second.
    """
    second = _one_second(int(freq), rate, channels)
    width = 2 * channels
    begin = (start % rate) * width
    end = begin + samples * width
    if end <= len(second):
        return second[begin:end]
    return second[begin:] + second[: end - len(second)]


# GitHub's macOS runners take 14 to 18 ms for a 10 ms sleep. A call with
# 10 ms frames then sends about half its packets, and the far end's jitter
# buffer counts nearly all of them late (measured there: 231 packets sent
# in 4 s where 450 were due, 222 of them late, 2.07 s of audio heard). That
# holds for any such call, so the tests that need short frames to arrive
# whole cannot run there; Linux runners and real Macs keep the pace.
#
# A run under the thread sanitizer is several times slower and ticks as
# unevenly, so it counts as the same.
COARSE_TIMERS = (sys.platform == "darwin" and bool(os.environ.get("CI"))) or (
    "TSAN_OPTIONS" in os.environ
)
short_frames_keep_pace = pytest.mark.skipif(
    COARSE_TIMERS, reason="this runner's timers are too coarse for 10 ms frames"
)
# The same timers make the two sides of a bridge tick unevenly, which the
# bridge counts as audio that came late: a handful of frames in a few
# seconds (measured there: 5 in a test that allows 3). Tests that tell a
# slip from no slip by such small counts cannot run there.
steady_timers = pytest.mark.skipif(
    COARSE_TIMERS, reason="this runner's timers are too coarse to count slips by"
)
# And how many frames a bridge may drop in a test where it should drop none:
# none on steady timers. On a coarse-timer runner the two sides tick
# unevenly, and running the whole suite starves the CPU, so a bridge that
# repacketises between two frame lengths drops far more (18 seen). The count
# there is at the runner's mercy, so the limit only guards against a bridge
# that drops wholesale.
STRAY_FRAMES = 25 if COARSE_TIMERS else 0

# The same timers make the measured share of a tone swing far below its
# steady value (0.20 seen on a resume while the suite loaded the machine),
# even when the leg is carrying audio. Where a steady runner checks for a
# clean tone (> HEARD in the test), a coarse one only confirms the leg is
# not silent.
COARSE_HEARD = 0.15


def share_at(pcm: bytes, rate: int, channels: int, freq: float) -> tuple[float, float]:
    """(level, share of the energy at ``freq``) of the first channel of ``pcm``.

    The share is near 1 for a clean tone at ``freq`` and near 0 for silence,
    noise or another frequency. It is the median over 50 ms pieces: a frame
    the jitter buffer dropped or repeated shifts the tone's phase, which
    would cancel a measurement taken over the whole stretch.
    """
    count = len(pcm) // (2 * channels)
    if count < rate // 10:
        return 0.0, 0.0
    samples = struct.unpack(f"<{count * channels}h", pcm[: count * channels * 2])[::channels]
    step = 2 * math.pi * freq / rate
    piece = rate // 20
    shares, total = [], 0.0
    for start in range(0, count - piece + 1, piece):
        part = samples[start : start + piece]
        energy = sum(x * x for x in part)
        total += energy
        if not energy:
            shares.append(0.0)
            continue
        re = sum(x * math.cos(step * i) for i, x in enumerate(part))
        im = sum(x * math.sin(step * i) for i, x in enumerate(part))
        shares.append(2 * (re * re + im * im) / (piece * energy))
    shares.sort()
    return math.sqrt(total / count), shares[len(shares) // 2]


def drain(call) -> None:
    with contextlib.suppress(BaresipError):
        call.audio.read(1 << 20)


async def seconds_heard(call, seconds: float) -> float:
    """How many seconds of audio ``call`` receives in ``seconds``."""
    drain(call)
    size, start = 0, time.monotonic()
    while time.monotonic() - start < seconds:
        await asyncio.sleep(0.01)
        size += len(call.audio.read(1 << 16))
    info = call.audio.info()
    return size / (2 * info.rx_channels * info.rx_sample_rate)


async def heard(sender, listener, freq: int, seconds: float = 1.0) -> tuple[float, float]:
    """Send a tone on ``sender`` for ``seconds``; what ``listener`` receives of it.

    The sender keeps a little audio queued ahead of the call's clock and
    makes up for a late wake-up, so a busy machine does not starve the call
    and put gaps of its own into the tone.
    """
    out = sender.audio.info()
    rate, channels, frame = out.tx_sample_rate, out.tx_channels, out.tx_sample_rate // 50
    # Queued ahead of the call's clock: 60 ms, or two of the call's own
    # frames when those are longer, so that it always finds a whole one.
    lead = max(3, 2 * out.tx_ptime_ms // 20)
    got = bytearray()
    written, start = 0, time.monotonic()
    settle, total = 0.5, seconds + 0.5
    listening = False
    while (elapsed := time.monotonic() - start) < total:
        due = int(elapsed / 0.02) + lead
        while written < due:
            with contextlib.suppress(BaresipError):
                sender.audio.write(tone(freq, rate, channels, frame, written * frame))
            written += 1
        # Let the tone reach the listener before measuring: the first part
        # of a second holds whatever was in flight.
        if not listening and elapsed >= settle:
            drain(listener)
            listening = True
        elif listening:
            with contextlib.suppress(BaresipError):
                got += listener.audio.read(1 << 16)
        await asyncio.sleep(0.01)
    info = listener.audio.info()
    return share_at(bytes(got), info.rx_sample_rate, info.rx_channels, freq)


async def carries(sender, listener, freq: int, seconds: float = 1.0) -> bool:
    """Whether a tone sent on ``sender`` arrives whole at ``listener``.

    Where short frames cannot keep pace (see ``COARSE_TIMERS``) and the
    sender's are shorter than 20 ms, the tone arrives in pieces whatever the
    code under test does; that it arrives at all is then what is checked.
    L16 at 44.1 and 48 kHz always has 10 ms frames, so its tests come here.
    """
    level, share = await heard(sender, listener, freq, seconds)
    if COARSE_TIMERS and sender.audio.info().tx_ptime_ms < 20:
        return level > 1000
    return share > 0.8
